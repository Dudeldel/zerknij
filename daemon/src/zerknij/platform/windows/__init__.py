"""Windows implementation of the platform capabilities.

Pure modules (`clock`, `paths`, `*_logic`) import nothing Windows-only and are tested on every
system; the others start with `assert sys.platform == "win32"`.
"""
