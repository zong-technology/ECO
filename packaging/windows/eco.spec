from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

packaging_dir = Path(SPECPATH).resolve()
root = packaging_dir.parents[1]
analysis = Analysis(
    [str(packaging_dir / "eco_entry.py")],
    pathex=[str(root)],
    datas=[
        (str(root / "eco" / "web"), "eco/web"),
        *collect_data_files("certifi"),
        *collect_data_files("tzdata"),
    ],
    hiddenimports=[
        "uvicorn.lifespan.on",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols.http.h11_impl",
        *collect_submodules("tzdata"),
    ],
    excludes=["setuptools"],
)
archive = PYZ(analysis.pure)
executable = EXE(
    archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="ECO",
    console=True,
    upx=False,
)
bundle = COLLECT(executable, analysis.binaries, analysis.datas, name="ECO", upx=False)
