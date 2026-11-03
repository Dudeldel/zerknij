"""Builds the Windows installer on Linux: `uv run python tools/windows_installer/build.py [--check]`
from `daemon/`, with ESP-IDF's `export.sh` and emsdk's `emsdk_env.sh` sourced first.

Stages a python-build-standalone runtime with the locked packages and the daemon's wheel, the web
display, the merged firmware image and the extensions in `build/windows-installer/stage/`, writes
`bundle.json` (`zerknij.paths.bundle()` reads it), checks the stage and compiles `zerknij.iss`
with Inno Setup under Wine in Docker into `dist/zerknij-setup-<version>.exe`. `--check` only
checks an existing stage.

Every step takes its command runner (and downloader) as a parameter, so the tests pass fakes.
"""

import argparse
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from zerknij import paths

HERE = Path(__file__).resolve().parent
DOCKERFILE = HERE / "Dockerfile"
ISS = HERE / "zerknij.iss"

# python-build-standalone (I0, LB3): the stripped variant has no *.pdb files.
PYTHON_VERSION = "3.12.16"
PBS_RELEASE = "20261026"
PBS_FILE = (
    f"cpython-{PYTHON_VERSION}+{PBS_RELEASE}-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
)
PBS_URL = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/"
    f"{PBS_RELEASE}/{PBS_FILE}"
)
PBS_SHA256 = "1f2ab53880fc67ea323398c6388e05af28addc99a8e389209f08a51fdff4b149"

# Inno Setup 6 (I0, LB4): the file jrsoftware.org links to; the hash was computed in I0.
INNO_FILE = "innosetup-6.7.4.exe"
INNO_URL = f"https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/{INNO_FILE}"
INNO_SHA256 = "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c"
INNO_IMAGE_NAME = "zerknij-iscc"

WINDOWS_PLATFORM = ["--python-platform", "x86_64-pc-windows-msvc", "--python-version", "3.12"]
# The only package built from source (I0, LB1): esptool 5.6.0 is an sdist on PyPI (pure Python).
NO_BINARY = "esptool"
JOBS = "-j8"  # minikube runs on pc30: no more than 8 build jobs

# The interpreter's `._pth` file: `PYTHON*` variables ignored; `import site` still processes the
# `.pth` files in site-packages (pywin32). It does not turn off the user site directory (I6 E2):
# every command of the installation and of the daemon passes `-s` for that.
PTH_FILE = "python312._pth"
PTH_LINES = ("python312.zip", "DLLs", "Lib", ".", "import site")

# Files `check_stage` requires (relative to the stage).
REQUIRED_FILES = (
    "runtime/python.exe",
    "runtime/pythonw.exe",
    f"runtime/{PTH_FILE}",
    "runtime/Lib/site-packages/zerknij/__init__.py",
    "share/ui/index.html",
    "share/extensions/chrome/manifest.json",
    "share/extensions/thunderbird/manifest.json",
)
SITE_PACKAGES = Path("runtime/Lib/site-packages")


class BuildError(Exception):
    """A step failed; `message` is shown and the build exits with code 1."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Completed:
    returncode: int
    stdout: str
    stderr: str


class Runner(Protocol):
    def __call__(self, argv: Sequence[str], *, cwd: Path | None = None) -> Completed: ...


type Fetch = Callable[[str, Path], None]
type Which = Callable[[str, str | None], str | None]


@dataclass(frozen=True)
class IdfTools:
    """ESP-IDF's own interpreter and `idf.py`: under `uv run` the `python` on `PATH` is the
    daemon's virtualenv, which lacks IDF's packages."""

    python: Path
    idf_py: Path


def run_ok(run: Runner, name: str, argv: Sequence[str], *, cwd: Path | None = None) -> str:
    """Runs a command and returns its stdout; a non-zero exit is a `BuildError` naming the tool
    (`name`, e.g. `esptool merge-bin`) with its output."""
    result = run(argv, cwd=cwd)
    if result.returncode != 0:
        output = "\n".join(part.rstrip() for part in (result.stdout, result.stderr) if part.strip())
        raise BuildError(f"{name} zakończył się kodem {result.returncode}:\n{output}")
    return result.stdout


def tool_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment for the build tools: without the virtualenv that `uv run` puts first on
    `PATH`, so ESP-IDF and emsdk see the shell they were sourced in."""
    env = dict(environ)
    venv = env.pop("VIRTUAL_ENV", None)
    if venv is not None:
        venv_bin = str(Path(venv) / "bin")
        entries = env.get("PATH", "").split(os.pathsep)
        env["PATH"] = os.pathsep.join(entry for entry in entries if entry != venv_bin)
    return env


def subprocess_runner(env: Mapping[str, str]) -> Runner:
    def run(argv: Sequence[str], *, cwd: Path | None = None) -> Completed:
        try:
            result = subprocess.run(
                [str(arg) for arg in argv],
                cwd=cwd,
                env=dict(env),
                capture_output=True,
                text=True,
                errors="replace",
                check=False,
            )
        except OSError as exc:
            raise BuildError(f"Nie można uruchomić {argv[0]}: {exc.strerror}") from None
        return Completed(result.returncode, result.stdout, result.stderr)

    return run


def url_fetch(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=60) as response, dest.open("wb") as out:
        shutil.copyfileobj(response, out)


# --- tools


IDF_EXPORT = ". ~/esp/esp-idf/export.sh"
EMSDK_ENV = ". ~/emsdk/emsdk_env.sh"


def check_tools(env: Mapping[str, str], which: Which) -> IdfTools:
    """All required tools at once; a missing one names the command that provides it."""
    path = env.get("PATH")
    missing: list[str] = []
    for name, hint in [
        ("git", "sudo apt install git"),
        ("uv", "curl -LsSf https://astral.sh/uv/install.sh | sh"),
        ("docker", "sudo apt install docker.io"),
    ]:
        if which(name, path) is None:
            missing.append(f"{name} (zainstaluj: {hint})")
    if which("idf.py", path) is None or "IDF_PATH" not in env or "IDF_PYTHON_ENV_PATH" not in env:
        missing.append(f"idf.py z IDF_PATH (uruchom najpierw: {IDF_EXPORT})")
    if which("emcmake", path) is None or "EMSDK" not in env:
        missing.append(f"emcmake z EMSDK (uruchom najpierw: {EMSDK_ENV})")
    if missing:
        raise BuildError("Brak narzędzi: " + "; ".join(missing))
    return IdfTools(
        python=Path(env["IDF_PYTHON_ENV_PATH"]) / "bin" / "python",
        idf_py=Path(env["IDF_PATH"]) / "tools" / "idf.py",
    )


# --- step 1: clean tree


@dataclass(frozen=True)
class Commit:
    """`HEAD` of a clean tree: `sha` (short) for `bundle.json`, `describe` as ESP-IDF computes
    the firmware's version (`git describe --always --tags --dirty`)."""

    sha: str
    describe: str


def check_clean_tree(repo: Path, run: Runner) -> Commit:
    """Refuses a change to any tracked file of the repo and untracked files in `daemon` and
    `display` (the installer and the firmware must match a commit)."""
    tracked = run_ok(
        run, "git status", ["git", "status", "--porcelain", "--untracked-files=no"], cwd=repo
    )
    untracked = run_ok(
        run,
        "git status",
        ["git", "status", "--porcelain", "--untracked-files=all", "--", "daemon", "display"],
        cwd=repo,
    )
    changed = sorted({line[3:] for line in (tracked + untracked).splitlines() if line.strip()})
    if changed:
        raise BuildError(f"Niezatwierdzone zmiany w {', '.join(changed)}; zbuduj z czystego drzewa")
    sha = run_ok(run, "git rev-parse", ["git", "rev-parse", "--short", "HEAD"], cwd=repo)
    describe = run_ok(
        run, "git describe", ["git", "describe", "--always", "--tags", "--dirty"], cwd=repo
    )
    return Commit(sha.strip(), describe.strip())


# --- step 2: runtime


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cached_download(url: str, sha256: str, dest: Path, fetch: Fetch) -> Path:
    """`dest`, downloaded from `url` only when absent; its SHA-256 is checked on every build. A
    file that does not match is removed, so the next build downloads it again."""
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        partial = dest.with_name(dest.name + ".part")
        try:
            fetch(url, partial)
        except OSError as exc:
            partial.unlink(missing_ok=True)
            raise BuildError(f"Nie można pobrać {url}: {exc}") from None
        partial.replace(dest)
    actual = sha256_of(dest)
    if actual != sha256:
        dest.unlink()
        raise BuildError(
            f"Suma SHA-256 pliku {dest.name} nie zgadza się (oczekiwana {sha256}, jest {actual}); "
            "plik usunięty"
        )
    return dest


def remove_pycache(root: Path) -> None:
    for directory in sorted(root.rglob("__pycache__"), reverse=True):
        shutil.rmtree(directory)


def stage_runtime(
    *, daemon: Path, stage: Path, cache: Path, work: Path, run: Runner, fetch: Fetch
) -> None:
    """The python-build-standalone runtime in `stage/runtime`, with the locked packages and the
    daemon's wheel installed into its `Lib/site-packages` for Windows."""
    archive = cached_download(PBS_URL, PBS_SHA256, cache / PBS_FILE, fetch)
    runtime = stage / "runtime"
    unpack = work / "unpack"
    for directory in (runtime, unpack):
        shutil.rmtree(directory, ignore_errors=True)
    unpack.mkdir(parents=True)
    with tarfile.open(archive) as tar:
        tar.extractall(unpack, filter="data")
    runtime.parent.mkdir(parents=True, exist_ok=True)
    (unpack / "python").rename(runtime)
    (runtime / PTH_FILE).write_text("".join(f"{line}\n" for line in PTH_LINES), encoding="utf-8")

    site = runtime / "Lib" / "site-packages"
    requirements = work / "requirements.txt"
    run_ok(
        run,
        "uv export",
        [
            "uv",
            "export",
            "--locked",
            "--no-dev",
            "--no-emit-project",
            "--format",
            "requirements-txt",
            "--output-file",
            str(requirements),
        ],
        cwd=daemon,
    )
    install = ["uv", "pip", "install", *WINDOWS_PLATFORM, "--target", str(site)]
    run_ok(
        run,
        "uv pip install",
        [
            *install,
            "--only-binary",
            ":all:",
            "--no-binary",
            NO_BINARY,
            "--require-hashes",
            "-r",
            str(requirements),
        ],
        cwd=daemon,
    )
    wheels = work / "wheel"
    shutil.rmtree(wheels, ignore_errors=True)
    run_ok(run, "uv build", ["uv", "build", "--wheel", "--out-dir", str(wheels)], cwd=daemon)
    built = sorted(wheels.glob("zerknij-*.whl"))
    if len(built) != 1:
        raise BuildError(f"Oczekiwano jednego koła zerknij w {wheels}, jest {len(built)}")
    run_ok(run, "uv pip install", [*install, "--no-deps", str(built[0])], cwd=daemon)
    # `--target` writes POSIX launcher stubs that are useless on Windows.
    shutil.rmtree(site / "bin", ignore_errors=True)
    remove_pycache(stage)


# --- step 3: web display


def stage_ui(*, display: Path, stage: Path, run: Runner) -> None:
    run_ok(
        run,
        "emcmake cmake",
        ["emcmake", "cmake", "-B", "build-web", "-G", "Ninja", "-DDS_PLATFORM=web"],
        cwd=display,
    )
    run_ok(run, "cmake --build", ["cmake", "--build", "build-web", JOBS], cwd=display)
    target = stage / "share" / "ui"
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    shutil.copyfile(display / "build-web" / "index.html", target / "index.html")


# --- step 4: firmware


def read_json(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BuildError(f"Nie można odczytać {path}: {exc}") from None
    if not isinstance(data, dict):
        raise BuildError(f"Nie można odczytać {path}: to nie obiekt JSON")
    return data


def merge_arguments(flasher_args: dict[str, object]) -> list[str]:
    """Flash settings and offset/file pairs (ascending offsets) of `flasher_args.json`."""
    settings = flasher_args.get("flash_settings")
    files = flasher_args.get("flash_files")
    if not isinstance(settings, dict) or not isinstance(files, dict):
        raise BuildError("flasher_args.json bez flash_settings lub flash_files")
    arguments: list[str] = []
    for key in ("flash_mode", "flash_size", "flash_freq"):
        arguments += ["--" + key.replace("_", "-"), str(settings[key])]
    for offset in sorted(files, key=lambda value: int(value, 16)):
        arguments += [offset, str(files[offset])]
    return arguments


def stage_firmware(
    *,
    display: Path,
    stage: Path,
    commit: Commit,
    build_dir: Path,
    sdkconfig: Path,
    idf: IdfTools,
    run: Runner,
) -> Path:
    """Builds the firmware afresh in the private `build_dir` with its own `sdkconfig` (from
    `sdkconfig.defaults`; the developer's `display/firmware/build` and `sdkconfig` stay as they
    are), checks its version against `commit.describe` and merges it into one image at offset 0,
    `stage/share/firmware/zerknij-<sha>.bin`."""
    shutil.rmtree(build_dir, ignore_errors=True)
    sdkconfig.unlink(missing_ok=True)
    run_ok(
        run,
        "idf.py set-target",
        [
            str(idf.python),
            str(idf.idf_py),
            "-C",
            str(display / "firmware"),
            "-B",
            str(build_dir),
            "-D",
            f"SDKCONFIG={sdkconfig}",
            "set-target",
            "esp32s3",
        ],
    )
    run_ok(run, "cmake --build", ["cmake", "--build", str(build_dir), JOBS])
    version = read_json(build_dir / "project_description.json").get("project_version")
    if version != commit.describe:
        raise BuildError(
            f"Firmware ma wersję {version}, a git describe daje {commit.describe}; "
            "zbuduj z czystego drzewa"
        )
    target = stage / "share" / "firmware"
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    image = target / f"zerknij-{commit.sha}.bin"
    flash = merge_arguments(read_json(build_dir / "flasher_args.json"))
    run_ok(
        run,
        "esptool merge-bin",
        [
            str(idf.python),
            "-m",
            "esptool",
            "--chip",
            "esp32s3",
            "merge-bin",
            "-o",
            str(image),
            *flash,
        ],
        cwd=build_dir,
    )
    return image


# --- step 5: extensions


EXTENSIONS = ("chrome", "thunderbird")


def stage_extensions(*, repo: Path, stage: Path, run: Runner) -> None:
    """The tracked files of the Chrome extension and the Thunderbird add-on (plan note 1)."""
    listed = run_ok(
        run,
        "git ls-files",
        ["git", "ls-files", "-z", "--", *(f"daemon/extensions/{name}" for name in EXTENSIONS)],
        cwd=repo,
    )
    target = stage / "share" / "extensions"
    shutil.rmtree(target, ignore_errors=True)
    for name in filter(None, listed.split("\0")):
        relative = Path(name).relative_to("daemon/extensions")
        (target / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repo / name, target / relative)


# --- step 6: bundle.json


def bundle_version(daemon: Path, sha: str) -> str:
    with (daemon / "pyproject.toml").open("rb") as file:
        version = tomllib.load(file)["project"]["version"]
    return f"{version}+{sha}"


def firmware_file(sha: str) -> str:
    return f"share/firmware/zerknij-{sha}.bin"


def write_manifest(stage: Path, version: str, commit: Commit) -> None:
    """`stage/bundle.json` in the schema of `zerknij.paths.bundle()`; the firmware's version is
    what the board reports (`git describe`, as ESP-IDF computed it)."""
    data = {
        "version": version,
        "commit": commit.sha,
        "firmware": {"file": firmware_file(commit.sha), "version": commit.describe},
    }
    (stage / paths.BUNDLE_FILE).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


# --- step 7: check


def check_stage(stage: Path) -> list[str]:
    """What is wrong with the stage; empty when it can be packed."""
    problems = [f"Brak pliku {name}" for name in REQUIRED_FILES if not (stage / name).is_file()]
    if (stage / SITE_PACKAGES / "bin").exists():
        problems.append(f"Zbędny katalog {(SITE_PACKAGES / 'bin').as_posix()}")
    pycache = sum(1 for _ in stage.rglob("__pycache__"))
    if pycache:
        problems.append(f"Zbędne katalogi __pycache__: {pycache}")
    if not (stage / paths.BUNDLE_FILE).is_file():
        return [*problems, f"Brak pliku {paths.BUNDLE_FILE}"]
    try:
        bundle = paths.bundle(stage / "runtime")
    except paths.BundleError as exc:
        return [*problems, exc.message]
    assert bundle is not None  # bundle.json exists
    commit = bundle.commit
    if not bundle.version.endswith(f"+{commit}"):
        problems.append(f"Wersja {bundle.version} nie kończy się na +{commit}")
    else:
        dist_info = f"zerknij-{bundle.version.removesuffix(f'+{commit}')}.dist-info"
        if not (stage / SITE_PACKAGES / dist_info).is_dir():
            problems.append(f"Brak katalogu {(SITE_PACKAGES / dist_info).as_posix()}")
    if bundle.firmware is None:
        problems.append("bundle.json bez firmware")
    else:
        file = bundle.firmware.file.relative_to(bundle.root).as_posix()
        if file != firmware_file(commit):
            problems.append(f"Firmware {file} nie pasuje do commita {commit}")
        if bundle.firmware.version.endswith("-dirty"):
            problems.append(
                f"Firmware {bundle.firmware.version} zbudowany z niezatwierdzonymi zmianami"
            )
    return problems


# --- step 8: Inno Setup in Docker


def image_tag(dockerfile: bytes) -> str:
    """The image name with a tag from the Dockerfile and the pinned Inno installer: a change to
    either builds a new image."""
    digest = hashlib.sha256(dockerfile + INNO_SHA256.encode()).hexdigest()
    return f"{INNO_IMAGE_NAME}:{digest[:12]}"


INNO_IMAGE = image_tag(DOCKERFILE.read_bytes())


def ensure_image(*, image: str, dockerfile: Path, context: Path, run: Runner) -> None:
    if run(["docker", "image", "inspect", image]).returncode == 0:
        return
    run_ok(
        run, "docker build", ["docker", "build", "-t", image, "-f", str(dockerfile), str(context)]
    )


# The prefix belongs to root (I0, LB4), so ISCC runs as root and the output is handed back.
ISCC_SCRIPT = 'wine "$ISCC" "$@"; code=$?; chown -R "$OWNER" /dist; exit $code'


def output_owner() -> str:
    """`uid:gid` that the container hands the output back to; the build runs on Linux only."""
    if sys.platform == "win32":
        raise BuildError("Instalator buduje się na Linuksie (Docker z Wine), nie na Windows")
    return f"{os.getuid()}:{os.getgid()}"


def compile_installer(
    *, stage: Path, iss: Path, dist: Path, version: str, image: str, owner: str, run: Runner
) -> Path:
    """`dist/zerknij-setup-<version>.exe` from `iss` and the stage; `owner` is `uid:gid`."""
    dist.mkdir(parents=True, exist_ok=True)
    exe = dist / f"zerknij-setup-{version}.exe"
    exe.unlink(missing_ok=True)
    run_ok(
        run,
        "ISCC (docker run)",
        [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{stage}:/stage:ro",
            "-v",
            f"{iss.parent}:/src:ro",
            "-v",
            f"{dist}:/dist",
            "-e",
            f"OWNER={owner}",
            image,
            "sh",
            "-c",
            ISCC_SCRIPT,
            "iscc",
            f"/DAppVersion={version}",
            "/DStage=Z:\\stage",
            "/OZ:\\dist",
            f"Z:\\src\\{iss.name}",
        ],
    )
    if not exe.is_file():
        raise BuildError(f"ISCC nie utworzył {exe}")
    return exe


# --- main


@dataclass(frozen=True)
class Layout:
    daemon: Path

    @property
    def repo(self) -> Path:
        return self.daemon.parent

    @property
    def root(self) -> Path:
        return self.daemon / "build" / "windows-installer"

    @property
    def cache(self) -> Path:
        return self.root / "cache"

    @property
    def stage(self) -> Path:
        return self.root / "stage"

    @property
    def work(self) -> Path:
        return self.root / "work"

    @property
    def dist(self) -> Path:
        return self.daemon / "dist"

    @property
    def firmware_build(self) -> Path:
        return self.root / "firmware-build"

    @property
    def sdkconfig(self) -> Path:
        return self.root / "sdkconfig"


class Progress:
    """Prints one line per step and remembers the current one for an unexpected error."""

    def __init__(self) -> None:
        self.current = "Narzędzia"

    def step(self, number: int, text: str) -> None:
        self.current = text
        print(f"[{number}/8] {text}", flush=True)


def report_problems(problems: list[str]) -> None:
    for problem in problems:
        print(f"✘ {problem}", file=sys.stderr)


def build(
    layout: Layout, env: Mapping[str, str], run: Runner, fetch: Fetch, progress: Progress
) -> Path:
    idf = check_tools(env, lambda name, path: shutil.which(name, path=path))
    progress.step(1, "Czyste drzewo")
    commit = check_clean_tree(layout.repo, run)
    version = bundle_version(layout.daemon, commit.sha)
    shutil.rmtree(layout.stage, ignore_errors=True)
    layout.stage.mkdir(parents=True)

    progress.step(2, f"Środowisko Pythona {PYTHON_VERSION} i pakiety dla Windows")
    stage_runtime(
        daemon=layout.daemon,
        stage=layout.stage,
        cache=layout.cache,
        work=layout.work,
        run=run,
        fetch=fetch,
    )
    progress.step(3, "Ekran web (Emscripten)")
    stage_ui(display=layout.repo / "display", stage=layout.stage, run=run)
    progress.step(4, "Firmware płytki (ESP-IDF)")
    stage_firmware(
        display=layout.repo / "display",
        stage=layout.stage,
        commit=commit,
        build_dir=layout.firmware_build,
        sdkconfig=layout.sdkconfig,
        idf=idf,
        run=run,
    )
    progress.step(5, "Rozszerzenia Chrome i Thunderbirda")
    stage_extensions(repo=layout.repo, stage=layout.stage, run=run)
    progress.step(6, f"bundle.json ({version})")
    write_manifest(layout.stage, version, commit)
    progress.step(7, "Sprawdzenie katalogu instalacji")
    problems = check_stage(layout.stage)
    if problems:
        report_problems(problems)
        raise BuildError("Katalog instalacji jest niekompletny")

    progress.step(8, "Instalator (Inno Setup w Dockerze)")
    context = layout.cache / "inno"
    cached_download(INNO_URL, INNO_SHA256, context / INNO_FILE, fetch)
    ensure_image(image=INNO_IMAGE, dockerfile=DOCKERFILE, context=context, run=run)
    return compile_installer(
        stage=layout.stage,
        iss=ISS,
        dist=layout.dist,
        version=version,
        image=INNO_IMAGE,
        owner=output_owner(),
        run=run,
    )


def main(argv: Sequence[str] | None = None, layout: Layout | None = None) -> int:
    parser = argparse.ArgumentParser(description="Buduje instalator Zerknij dla Windows.")
    parser.add_argument("--check", action="store_true", help="tylko sprawdza istniejący stage")
    args = parser.parse_args(argv)
    if layout is None:
        layout = Layout(HERE.parents[1])
    if args.check:
        problems = check_stage(layout.stage)
        report_problems(problems)
        if not problems:
            print(f"Katalog instalacji w porządku: {layout.stage}")
        return 1 if problems else 0
    env = tool_env(os.environ)
    progress = Progress()
    try:
        exe = build(layout, env, subprocess_runner(env), url_fetch, progress)
    except BuildError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    except (OSError, KeyError, ValueError, tarfile.TarError, http.client.HTTPException) as exc:
        print(
            f"Krok „{progress.current}” nie powiódł się: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    print(f"Gotowe: {exe} ({exe.stat().st_size} B, SHA-256 {sha256_of(exe)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
