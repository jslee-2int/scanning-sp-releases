# PyInstaller spec — run through installer\build.ps1 (onedir build, packaged by Inno Setup).
# Camera (MVCAMSDK) and Thorlabs XA DLLs are NOT bundled: they come with the vendor
# SDK/driver installs that the target PC needs anyway. Same for libusb0.dll (spectrometer),
# which the ENLIGHTEN driver install puts in System32.
from pathlib import Path

ROOT = Path(SPECPATH).parent

# Qt modules the app never imports; keeps the build ~150 MB smaller
QT_EXCLUDES = [f"PySide6.{m}" for m in (
    "QtWebEngineCore", "QtWebEngineWidgets", "QtWebEngineQuick", "QtWebChannel", "QtWebSockets",
    "QtPdf", "QtPdfWidgets", "QtQml", "QtQuick", "QtQuickWidgets", "QtQuick3D", "Qt3DCore",
    "Qt3DRender", "QtMultimedia", "QtMultimediaWidgets", "QtCharts", "QtDataVisualization",
    "QtGraphs", "QtSql", "QtTest", "QtBluetooth", "QtNfc", "QtPositioning", "QtLocation",
    "QtSensors", "QtSerialPort", "QtRemoteObjects", "QtScxml", "QtTextToSpeech", "QtDesigner",
    "QtHelp", "QtUiTools", "QtSpatialAudio", "QtHttpServer")]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "scanner" / "gui" / "assets"), "scanner/gui/assets")],
    # pyqtgraph imports these via importlib (invisible to PyInstaller) and fails without them
    hiddenimports=["usb.backend.libusb0", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
                   "pyvisa.ctwrapper", "pyvisa.resources"],
    excludes=QT_EXCLUDES + ["tkinter", "unittest", "matplotlib", "PIL"],  # not pydoc: pyqtgraph needs it
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ScanningSP",
    icon=str(ROOT / "scanner" / "gui" / "assets" / "app.ico"),
    version=str(Path(SPECPATH) / "build" / "version_info.txt"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="ScanningSP", upx=False)
