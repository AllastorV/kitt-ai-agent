import ctypes
import sys

from tests.live.live_kit import only_live

pytestmark = only_live()


def test_windows_build_supports_capture_exclusion():
    assert sys.getwindowsversion().build >= 19041, "çerçevenin kayıtta gizlenmesi için Windows 10 2004 ve üstü gerekir"


def test_process_is_per_monitor_dpi_aware():
    awareness = ctypes.c_int()
    ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(awareness))
    assert awareness.value == 2


def test_comtypes_builds_the_uia_client():
    from kitt.core.ui_tree import UiaTree, default_tree

    assert isinstance(default_tree(), UiaTree), "comtypes yüklü değil"
    uia, mod = UiaTree()._client()
    assert uia is not None and hasattr(mod, "UIA_InvokePatternId")


def test_gui_and_image_libraries_import():
    import PIL.ImageGrab
    import PyQt6.QtWidgets

    assert PIL.ImageGrab.grab(bbox=(0, 0, 4, 4)).size == (4, 4)
