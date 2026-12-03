# -*- mode: python ; coding: utf-8 -*-
"""Reproducible PyInstaller build: one-file windowed EXE with the web UI.

Only Qt modules used by the QtWebEngine host are kept; the rest of PySide6
(3D, Charts, Multimedia, SQL, serial, ...) is excluded to cut extraction time.
The post-Analysis filter also drops QtWebEngine debug/devtools resources,
unused QML modules, IDE tools, and Qt translations. This is what keeps the
release EXE near 130 MB instead of 220+ MB.
"""

import os

EXCLUDES = [
    "unittest",
    "pydoc",
    "doctest",
    "customtkinter",
    "tkinter",
    "lxml",
    "html5lib",
    "lxml_html_clean",
    "cssselect",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "webview",
    "pythonnet",
    "clr",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtBluetooth",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtDesigner",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtHelp",
    "PySide6.QtHttpServer",
    "PySide6.QtLocation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtNetworkAuth",
    "PySide6.QtNfc",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtPositioning",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialBus",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtSql",
    "PySide6.QtStateMachine",
    "PySide6.QtTest",
    "PySide6.QtTextToSpeech",
    "PySide6.QtUiTools",
    "PySide6.QtWebSockets",
    "PySide6.QtWebView",
]

# Qt DLLs that the Widgets-based QtWebEngine host actually links or loads.
# Everything else in PySide6 is optional and is removed after analysis.
KEEP_QT_DLLS = {
    "Qt6Core.dll",
    "Qt6Gui.dll",
    "Qt6Network.dll",
    "Qt6OpenGL.dll",
    "Qt6Positioning.dll",
    "Qt6PrintSupport.dll",
    "Qt6Qml.dll",
    "Qt6QmlMeta.dll",
    "Qt6QmlModels.dll",
    "Qt6QmlWorkerScript.dll",
    "Qt6Quick.dll",
    "Qt6QuickWidgets.dll",
    "Qt6WebChannel.dll",
    "Qt6WebEngineCore.dll",
    "Qt6WebEngineWidgets.dll",
    "Qt6Widgets.dll",
}

KEEP_PYSIDE_PYDS = {
    "QtCore.pyd",
    "QtGui.pyd",
    "QtNetwork.pyd",
    "QtOpenGL.pyd",
    "QtPositioning.pyd",
    "QtPrintSupport.pyd",
    "QtQml.pyd",
    "QtQuick.pyd",
    "QtQuickWidgets.pyd",
    "QtWebChannel.pyd",
    "QtWebEngineCore.pyd",
    "QtWebEngineWidgets.pyd",
    "QtWidgets.pyd",
}

KEEP_PYSIDE_PLUGINS = {
    "imageformats/qico.dll",
    "networkinformation/qnetworklistmanager.dll",
    "platforms/qwindows.dll",
    "styles/qmodernwindowsstyle.dll",
    "tls/qcertonlybackend.dll",
    "tls/qopensslbackend.dll",
    "tls/qschannelbackend.dll",
}

KEEP_WEBENGINE_RESOURCES = {
    "icudtl.dat",
    "qtwebengine_resources.pak",
    "qtwebengine_resources_100p.pak",
    "qtwebengine_resources_200p.pak",
    "v8_context_snapshot.bin",
}

KEEP_WEBENGINE_LOCALES = {"en-US.pak", "ru.pak"}

KEEP_QT_TRANSLATIONS = {
    "qtbase_ru.qm",
    "qt_ru.qm",
    "qtwebengine_en.qm",
    "qtwebengine_ru.qm",
}


def _norm(name: str) -> str:
    return name.replace("\\", "/")


def _keep_binary(entry):
    name = _norm(entry[0])
    if not name.startswith("PySide6/"):
        return True

    base = name.rsplit("/", 1)[-1]

    if name.startswith("PySide6/plugins/"):
        rel = name[len("PySide6/plugins/") :]
        return rel in KEEP_PYSIDE_PLUGINS

    if name.startswith("PySide6/qml/"):
        return False

    if base in KEEP_QT_DLLS or base in KEEP_PYSIDE_PYDS:
        return True

    if base in {"QtWebEngineProcess.exe", "opengl32sw.dll"}:
        return True

    if base in {"pyside6.abi3.dll", "pyside6qml.abi3.dll"}:
        return True

    if base.startswith("MSVCP") or base.startswith("VCRUNTIME"):
        return True

    if base.startswith("libEGL") or base.startswith("libGLESv2"):
        return True

    if base.startswith("d3dcompiler_"):
        return True

    return False


def _keep_data(entry):
    name = _norm(entry[0])
    if not name.startswith("PySide6/"):
        return True

    base = name.rsplit("/", 1)[-1]

    if name.startswith("PySide6/resources/"):
        return base in KEEP_WEBENGINE_RESOURCES

    if name.startswith("PySide6/translations/qtwebengine_locales/"):
        return base in KEEP_WEBENGINE_LOCALES

    if name.startswith("PySide6/translations/"):
        return base in KEEP_QT_TRANSLATIONS

    if name.startswith("PySide6/qml/"):
        return False

    if "/metatypes/" in name or name.endswith((".pyi", ".qmltypes")):
        return False

    return True


a = Analysis(
    ["desktop_app.py"],
    pathex=[],
    binaries=[],
    datas=[("web", "web")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)
a.binaries = [entry for entry in a.binaries if _keep_binary(entry)]
a.datas = [entry for entry in a.datas if _keep_data(entry)]
pyz = PYZ(a.pure)

splash = Splash(
    "web/assets/splash.png",
    binaries=a.binaries,
    datas=a.datas,
    text_pos=(64, 258),
    text_size=10,
    # "Segoe UI" cannot be passed here: the generated Tcl writes the family
    # unquoted, and Tcl only takes the first word. TkDefaultFont (Arial on
    # Windows) covers Cyrillic fine.
    text_color="#9fb0c8",
    text_default="\u041f\u043e\u0434\u0433\u043e\u0442\u043e\u0432\u043a\u0430\u2026",
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    splash,
    splash.binaries,
    name="DownloadSongForLazyPipl",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=["web/assets/app.ico"],
)
