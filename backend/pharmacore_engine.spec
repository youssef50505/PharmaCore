# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir specification for the PharmaCore ERP desktop backend sidecar.

Build from backend/:
    pyinstaller --clean --noconfirm pharmacore_engine.spec
"""
from PyInstaller.utils.hooks import collect_data_files, collect_submodules


def _safe_collect_submodules(pkg: str) -> list[str]:
    try:
        return collect_submodules(pkg)
    except Exception:
        return []


def _safe_collect_data_files(pkg: str) -> list[tuple[str, str]]:
    try:
        return collect_data_files(pkg)
    except Exception:
        return []


datas = [
    ("migrations", "migrations"),
    ("alembic.ini", "."),
    ("app/shared/fonts", "app/shared/fonts"),
]
datas += _safe_collect_data_files("tzdata")
datas += _safe_collect_data_files("arabic_reshaper")

hiddenimports = sorted(
    set(
        [
            # Uvicorn runtime & protocol loaders
            "uvicorn",
            "uvicorn.logging",
            "uvicorn.loops",
            "uvicorn.loops.auto",
            "uvicorn.loops.asyncio",
            "uvicorn.protocols",
            "uvicorn.protocols.http",
            "uvicorn.protocols.http.auto",
            "uvicorn.protocols.http.h11_impl",
            "uvicorn.protocols.http.httptools_impl",
            "uvicorn.protocols.websockets",
            "uvicorn.protocols.websockets.auto",
            "uvicorn.protocols.websockets.websockets_impl",
            "uvicorn.protocols.websockets.wsproto_impl",
            "uvicorn.lifespan",
            "uvicorn.lifespan.on",
            "uvicorn.lifespan.off",
            # Password hashing / auth / validation
            "passlib.handlers",
            "passlib.handlers.pbkdf2",
            "passlib.handlers.bcrypt",
            "email_validator",
            "multipart",
            "python_multipart",
            "jwt",
            "cryptography",
            # SQLAlchemy dialects & Alembic migrations
            "sqlalchemy.dialects.sqlite",
            "sqlalchemy.dialects.postgresql",
            "psycopg2",
            "alembic",
            "alembic.config",
            "alembic.command",
            "alembic.script",
            "alembic.runtime.migration",
            # Reporting, exports & Arabic PDF shaping
            "reportlab",
            "openpyxl",
            "arabic_reshaper",
            "bidi",
            "bidi.algorithm",
            "PIL",
            "tzdata",
        ]
        + collect_submodules("app")
        + _safe_collect_submodules("uvicorn")
        + _safe_collect_submodules("passlib.handlers")
        + _safe_collect_submodules("alembic")
        + _safe_collect_submodules("reportlab")
        + _safe_collect_submodules("openpyxl")
        + _safe_collect_submodules("sentry_sdk")
    )
)

a = Analysis(
    ["sidecar_entry.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "matplotlib", "numpy", "scipy"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="pharmacore-engine",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="pharmacore-engine",
)
