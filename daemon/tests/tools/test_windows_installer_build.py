"""`tools/windows_installer/build.py`: every command goes through a fake runner; nothing here
starts git, uv, Docker, Wine, ESP-IDF, emsdk or the network."""

import hashlib
import json
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from tools.windows_installer import build
from tools.windows_installer.build import BuildError, Completed, IdfTools
from zerknij import paths

# The installer is built on Linux only (POSIX paths, Docker, the owner's uid).
pytestmark = pytest.mark.linux_only

SHA = "abc1234"
VERSION = f"0.1.0+{SHA}"
IDF = IdfTools(python=Path("/idf/env/bin/python"), idf_py=Path("/idf/tools/idf.py"))

type Handler = Callable[[list[str], Path | None], Completed | None]


class FakeRunner:
    """Records every command; `handler` may answer one (and create files), else exit code 0."""

    def __init__(self, handler: Handler | None = None) -> None:
        self.calls: list[tuple[list[str], Path | None]] = []
        self.handler = handler

    def __call__(self, argv: Sequence[str], *, cwd: Path | None = None) -> Completed:
        args = [str(arg) for arg in argv]
        self.calls.append((args, cwd))
        if self.handler is not None:
            answer = self.handler(args, cwd)
            if answer is not None:
                return answer
        return Completed(0, "", "")

    def commands(self) -> list[list[str]]:
        return [args for args, _ in self.calls]


def ok(stdout: str = "") -> Completed:
    return Completed(0, stdout, "")


def make_stage(stage: Path, commit: str = SHA) -> Path:
    """A stage that `check_stage` accepts."""
    files = [
        "runtime/python.exe",
        "runtime/pythonw.exe",
        "runtime/Lib/site-packages/zerknij/__init__.py",
        "runtime/Lib/site-packages/zerknij-0.1.0.dist-info/METADATA",
        "share/ui/index.html",
        "share/extensions/chrome/manifest.json",
        "share/extensions/thunderbird/manifest.json",
        f"share/firmware/zerknij-{commit}.bin",
    ]
    for name in files:
        (stage / name).parent.mkdir(parents=True, exist_ok=True)
        (stage / name).write_bytes(b"x")
    build.write_manifest(stage, f"0.1.0+{commit}", commit)
    return stage


# --- step 1: clean tree


def test_dirty_tree_refused(tmp_path: Path) -> None:
    def handler(args: list[str], cwd: Path | None) -> Completed | None:
        if args[:2] == ["git", "status"]:
            return ok(" M daemon/src/zerknij/cli.py\n?? display/src/new.c\n")
        return ok("abc1234\n")

    run = FakeRunner(handler)
    with pytest.raises(BuildError) as error:
        build.check_clean_tree(tmp_path, run)
    assert error.value.message == (
        "Niezatwierdzone zmiany w daemon/src/zerknij/cli.py, display/src/new.c; "
        "zbuduj z czystego drzewa"
    )


def test_clean_tree_gives_short_sha(tmp_path: Path) -> None:
    def handler(args: list[str], cwd: Path | None) -> Completed | None:
        if args[:2] == ["git", "rev-parse"]:
            return ok("abc1234\n")
        return ok("")

    run = FakeRunner(handler)
    assert build.check_clean_tree(tmp_path, run) == "abc1234"
    assert (
        ["git", "status", "--porcelain", "--untracked-files=all", "--", "daemon", "display"],
        tmp_path,
    ) in run.calls
    assert (["git", "rev-parse", "--short", "HEAD"], tmp_path) in run.calls


# --- step 2: runtime


def test_runtime_checksum_mismatch_stops(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    archive = cache / build.PBS_FILE
    archive.write_bytes(b"not the pinned archive")
    fetched: list[str] = []
    run = FakeRunner()

    with pytest.raises(BuildError) as error:
        build.stage_runtime(
            daemon=tmp_path,
            stage=tmp_path / "stage",
            cache=cache,
            work=tmp_path / "work",
            run=run,
            fetch=lambda url, dest: fetched.append(url),
        )

    assert "SHA-256" in error.value.message
    assert build.PBS_FILE in error.value.message
    assert fetched == []  # present in the cache: not downloaded again
    assert run.calls == []  # nothing installed
    assert not (tmp_path / "stage" / "runtime").exists()


def test_download_checked_too(tmp_path: Path) -> None:
    def fetch(url: str, dest: Path) -> None:
        dest.write_bytes(b"tampered")

    with pytest.raises(BuildError):
        build.cached_download("https://example.invalid/f", "0" * 64, tmp_path / "f", fetch)
    assert not (tmp_path / "f").exists()  # the next build downloads it again


def test_cached_download_accepts_pinned_file(tmp_path: Path) -> None:
    data = b"pinned"
    digest = hashlib.sha256(data).hexdigest()

    def fetch(url: str, dest: Path) -> None:
        dest.write_bytes(data)

    path = build.cached_download("https://example.invalid/f", digest, tmp_path / "f", fetch)
    assert path.read_bytes() == data


# --- step 4: firmware


def firmware_build_handler(build_dir: Path, version: str) -> Handler:
    def handler(args: list[str], cwd: Path | None) -> Completed | None:
        if args[:2] == ["cmake", "--build"]:
            build_dir.mkdir(parents=True, exist_ok=True)
            (build_dir / "project_description.json").write_text(
                json.dumps({"project_version": version}), encoding="utf-8"
            )
            (build_dir / "flasher_args.json").write_text(
                json.dumps(
                    {
                        "flash_settings": {
                            "flash_mode": "dio",
                            "flash_size": "8MB",
                            "flash_freq": "80m",
                        },
                        "flash_files": {
                            "0x10000": "zerknij_display.bin",
                            "0x0": "bootloader/bootloader.bin",
                            "0x8000": "partition_table/partition-table.bin",
                        },
                        "extra_esptool_args": {"chip": "esp32s3"},
                    }
                ),
                encoding="utf-8",
            )
        return None

    return handler


def test_firmware_version_must_match_sha(tmp_path: Path) -> None:
    display = tmp_path / "display"
    build_dir = display / "firmware" / "build"
    run = FakeRunner(firmware_build_handler(build_dir, "deadbee-dirty"))

    with pytest.raises(BuildError) as error:
        build.stage_firmware(display=display, stage=tmp_path / "stage", sha=SHA, idf=IDF, run=run)

    assert "deadbee-dirty" in error.value.message
    assert SHA in error.value.message
    # No CMakeCache.txt yet: set-target, not reconfigure.
    assert run.commands()[0] == [
        str(IDF.python),
        str(IDF.idf_py),
        "-C",
        str(display / "firmware"),
        "-B",
        str(build_dir),
        "set-target",
        "esp32s3",
    ]
    assert run.commands()[1] == ["cmake", "--build", str(build_dir), "-j8"]
    assert not any("merge-bin" in args for args in run.commands())


def test_merge_uses_flasher_args(tmp_path: Path) -> None:
    display = tmp_path / "display"
    build_dir = display / "firmware" / "build"
    build_dir.mkdir(parents=True)
    (build_dir / "CMakeCache.txt").write_text("", encoding="utf-8")
    run = FakeRunner(firmware_build_handler(build_dir, SHA))
    stage = tmp_path / "stage"

    image = build.stage_firmware(display=display, stage=stage, sha=SHA, idf=IDF, run=run)

    assert image == stage / "share" / "firmware" / f"zerknij-{SHA}.bin"
    assert run.commands()[0][-1] == "reconfigure"
    merge, cwd = run.calls[-1]
    assert cwd == build_dir  # flash_files are relative to the build directory
    assert merge == [
        str(IDF.python),
        "-m",
        "esptool",
        "--chip",
        "esp32s3",
        "merge-bin",
        "-o",
        str(image),
        "--flash-mode",
        "dio",
        "--flash-size",
        "8MB",
        "--flash-freq",
        "80m",
        "0x0",
        "bootloader/bootloader.bin",
        "0x8000",
        "partition_table/partition-table.bin",
        "0x10000",
        "zerknij_display.bin",
    ]


# --- step 5: extensions


def test_extensions_copy_tracked_files_only(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    extensions = repo / "daemon" / "extensions"
    tracked = [
        "chrome/manifest.json",
        "chrome/lib/daemon_link.js",
        "thunderbird/manifest.json",
    ]
    for name in [*tracked, "chrome/notes.txt", "thunderbird/lib/.swp"]:
        (extensions / name).parent.mkdir(parents=True, exist_ok=True)
        (extensions / name).write_text(name, encoding="utf-8")

    def handler(args: list[str], cwd: Path | None) -> Completed | None:
        if args[:2] == ["git", "ls-files"]:
            return ok("".join(f"daemon/extensions/{name}\0" for name in tracked))
        return None

    run = FakeRunner(handler)
    stage = tmp_path / "stage"
    build.stage_extensions(repo=repo, stage=stage, run=run)

    assert run.calls == [
        (
            [
                "git",
                "ls-files",
                "-z",
                "--",
                "daemon/extensions/chrome",
                "daemon/extensions/thunderbird",
            ],
            repo,
        )
    ]
    root = stage / "share" / "extensions"
    copied = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
    assert copied == sorted(tracked)
    assert (root / "chrome/lib/daemon_link.js").read_text(encoding="utf-8") == (
        "chrome/lib/daemon_link.js"
    )


# --- step 6: bundle.json


def test_manifest_matches_bundle_schema(tmp_path: Path) -> None:
    stage = tmp_path / "stage"
    firmware = stage / "share" / "firmware" / f"zerknij-{SHA}.bin"
    firmware.parent.mkdir(parents=True)
    firmware.write_bytes(b"\xe9")
    (stage / "runtime").mkdir()

    build.write_manifest(stage, VERSION, SHA)

    read = paths.bundle(stage / "runtime")
    assert read is not None
    assert read.root == stage.absolute()
    assert read.version == VERSION
    assert read.commit == SHA
    assert read.firmware is not None
    assert read.firmware.file == firmware.absolute()
    assert read.firmware.version == SHA


def test_version_from_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "zerknij"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    assert build.bundle_version(tmp_path, SHA) == VERSION


# --- step 7: check


def test_check_stage_accepts_a_complete_stage(tmp_path: Path) -> None:
    assert build.check_stage(make_stage(tmp_path / "stage")) == []


def test_check_stage_reports_missing_files(tmp_path: Path) -> None:
    stage = make_stage(tmp_path / "stage")
    (stage / "share" / "ui" / "index.html").unlink()
    (stage / "runtime" / "pythonw.exe").unlink()
    (stage / "runtime" / "Lib" / "site-packages" / "bin").mkdir()
    (stage / "runtime" / "Lib" / "site-packages" / "zerknij" / "__pycache__").mkdir()

    problems = build.check_stage(stage)

    assert "Brak pliku share/ui/index.html" in problems
    assert "Brak pliku runtime/pythonw.exe" in problems
    assert "Zbędny katalog runtime/Lib/site-packages/bin" in problems
    assert "Zbędne katalogi __pycache__: 1" in problems


def test_check_stage_reports_missing_manifest(tmp_path: Path) -> None:
    stage = make_stage(tmp_path / "stage")
    (stage / "bundle.json").unlink()
    assert "Brak pliku bundle.json" in build.check_stage(stage)


def test_check_stage_reports_sha_mismatch(tmp_path: Path) -> None:
    stage = make_stage(tmp_path / "stage")
    (stage / "share" / "firmware" / "zerknij-1234567.bin").write_bytes(b"x")
    manifest = stage / "bundle.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["firmware"]["file"] = "share/firmware/zerknij-1234567.bin"
    data["firmware"]["version"] = "1234567"
    manifest.write_text(json.dumps(data), encoding="utf-8")

    problems = build.check_stage(stage)

    assert "Firmware share/firmware/zerknij-1234567.bin nie pasuje do commita abc1234" in problems
    assert "Wersja firmware 1234567 nie pasuje do commita abc1234" in problems


def test_check_stage_reports_version_without_sha(tmp_path: Path) -> None:
    stage = make_stage(tmp_path / "stage")
    build.write_manifest(stage, "0.1.0+1234567", SHA)
    assert "Wersja 0.1.0+1234567 nie kończy się na +abc1234" in build.check_stage(stage)


# --- tools


def test_missing_tool_named() -> None:
    def which(name: str, path: str | None) -> str | None:
        return None if name in {"idf.py", "docker"} else f"/usr/bin/{name}"

    env = {"PATH": "/usr/bin", "EMSDK": "/emsdk"}  # no IDF_PATH
    with pytest.raises(BuildError) as error:
        build.check_tools(env, which)
    message = error.value.message
    assert "idf.py" in message
    assert ". ~/esp/esp-idf/export.sh" in message
    assert "docker" in message
    assert "emcmake" not in message
    assert "git" not in message


def test_idf_needs_its_environment() -> None:
    def which(name: str, path: str | None) -> str | None:
        return f"/bin/{name}"

    with pytest.raises(BuildError) as error:
        build.check_tools({"PATH": "/bin", "IDF_PATH": "/idf"}, which)
    assert ". ~/esp/esp-idf/export.sh" in error.value.message
    assert ". ~/emsdk/emsdk_env.sh" in error.value.message


def test_tools_found() -> None:
    def which(name: str, path: str | None) -> str | None:
        return f"/bin/{name}"

    env = {
        "PATH": "/bin",
        "IDF_PATH": "/idf",
        "IDF_PYTHON_ENV_PATH": "/idf-env",
        "EMSDK": "/emsdk",
    }
    assert build.check_tools(env, which) == IdfTools(
        python=Path("/idf-env/bin/python"), idf_py=Path("/idf/tools/idf.py")
    )


def test_tool_env_drops_the_virtualenv() -> None:
    env = build.tool_env({"PATH": "/w/.venv/bin:/usr/bin", "VIRTUAL_ENV": "/w/.venv", "HOME": "/h"})
    assert env == {"PATH": "/usr/bin", "HOME": "/h"}


# --- step 8: Inno Setup in Docker


def test_iscc_command_line(tmp_path: Path) -> None:
    stage, dist = tmp_path / "stage", tmp_path / "dist"
    stage.mkdir()
    iss = tmp_path / "src" / "zerknij.iss"
    iss.parent.mkdir()
    iss.write_text("", encoding="utf-8")

    def handler(args: list[str], cwd: Path | None) -> Completed | None:
        if args[:2] == ["docker", "run"]:
            (dist / f"zerknij-setup-{VERSION}.exe").write_bytes(b"MZ")
        return None

    run = FakeRunner(handler)
    exe = build.compile_installer(
        stage=stage,
        iss=iss,
        dist=dist,
        version=VERSION,
        image="zerknij-iscc:0123456789ab",
        owner="1000:1000",
        run=run,
    )

    assert exe == dist / f"zerknij-setup-{VERSION}.exe"
    docker_run = run.commands()[-1]
    assert docker_run[:3] == ["docker", "run", "--rm"]
    assert f"{stage}:/stage:ro" in docker_run
    assert f"{iss.parent}:/src:ro" in docker_run
    assert f"{dist}:/dist" in docker_run
    assert "OWNER=1000:1000" in docker_run
    assert "zerknij-iscc:0123456789ab" in docker_run
    assert docker_run[-4:] == [
        f"/DAppVersion={VERSION}",
        "/DStage=Z:\\stage",
        "/OZ:\\dist",
        "Z:\\src\\zerknij.iss",
    ]


def test_iscc_without_output_fails(tmp_path: Path) -> None:
    (tmp_path / "zerknij.iss").write_text("", encoding="utf-8")
    with pytest.raises(BuildError):
        build.compile_installer(
            stage=tmp_path,
            iss=tmp_path / "zerknij.iss",
            dist=tmp_path / "dist",
            version=VERSION,
            image="zerknij-iscc:x",
            owner="1000:1000",
            run=FakeRunner(),
        )


def test_image_built_only_when_missing(tmp_path: Path) -> None:
    present = FakeRunner()
    build.ensure_image(
        image="zerknij-iscc:x", dockerfile=tmp_path / "Dockerfile", context=tmp_path, run=present
    )
    assert present.commands() == [["docker", "image", "inspect", "zerknij-iscc:x"]]

    def missing(args: list[str], cwd: Path | None) -> Completed | None:
        return Completed(1, "", "No such image") if args[1] == "image" else None

    absent = FakeRunner(missing)
    build.ensure_image(
        image="zerknij-iscc:x", dockerfile=tmp_path / "Dockerfile", context=tmp_path, run=absent
    )
    assert absent.commands()[-1] == [
        "docker",
        "build",
        "-t",
        "zerknij-iscc:x",
        "-f",
        str(tmp_path / "Dockerfile"),
        str(tmp_path),
    ]


def test_image_tag_follows_the_dockerfile() -> None:
    assert build.image_tag(b"FROM a\n") != build.image_tag(b"FROM b\n")
    assert build.INNO_IMAGE == build.image_tag(build.DOCKERFILE.read_bytes())
    assert build.INNO_IMAGE.startswith("zerknij-iscc:")


def test_failed_command_stops_with_its_output(tmp_path: Path) -> None:
    def handler(args: list[str], cwd: Path | None) -> Completed | None:
        return Completed(2, "out line", "fatal: not a git repository")

    with pytest.raises(BuildError) as error:
        build.check_clean_tree(tmp_path, FakeRunner(handler))
    assert "fatal: not a git repository" in error.value.message
    assert "out line" in error.value.message


# --- zerknij.iss


def test_iss_pins() -> None:
    raw = build.ISS.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 with BOM: ISCC reads it as UTF-8
    text = raw.decode("utf-8-sig")
    for line in [
        "AppId={{951C9B36-8EA1-48C2-96D5-B768F7F70A27}",
        "AppName=Zerknij",
        "AppVersion={#AppVersion}",
        "PrivilegesRequired=lowest",
        "DefaultDirName={autopf}\\Zerknij",
        "DisableProgramGroupPage=yes",
        "ArchitecturesAllowed=x64compatible",
        "ArchitecturesInstallIn64BitMode=x64compatible",
        "MinVersion=10.0.22000",
        "OutputBaseFilename=zerknij-setup-{#AppVersion}",
    ]:
        assert line in text.splitlines(), line
    assert 'MessagesFile: "compiler:Languages\\Polish.isl"' in text
    assert "bundle-install --report" in text
    assert "service-stop" in text
    assert "bundle-uninstall" in text
    assert 'Type: filesandordirs; Name: "{app}"' in text
    uninstall_step = text[text.index("usPostUninstall") :]
    assert "DelTree(ExpandConstant('{userappdata}\\zerknij')" in uninstall_step
    assert "DelTree(ExpandConstant('{localappdata}\\zerknij')" in uninstall_step
    for message in [
        "Nie udało się zatrzymać daemona Zerknij. Zamknij go i uruchom instalator ponownie.",
        "Nie udało się uruchomić daemona Zerknij.",
        "Rozszerzenie w Chrome/Edge i dodatek w Thunderbirdzie usuń ręcznie w ustawieniach "
        "przeglądarki i Thunderbirda.",
        "Zerknij – ustawienia",
        "Zerknij – ekran",
        "Otwórz ustawienia",
    ]:
        assert message in text, message
