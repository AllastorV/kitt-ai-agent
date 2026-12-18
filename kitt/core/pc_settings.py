from __future__ import annotations

import ctypes
import re
import subprocess
from typing import Callable

from kitt.core.i18n import t

SETTINGS_ACTIONS = frozenset({
    "volume_set", "audio_output", "brightness_set", "wifi_on", "wifi_off", "wifi_status",
    "sleep", "shutdown", "restart", "power_cancel",
})
POWER_ACTIONS = frozenset({"sleep", "shutdown", "restart"})

_VOLUME_PS = r"""
Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume { int f(); int g(); int h(); int i(); int SetMasterVolumeLevelScalar(float fLevel, System.Guid pguidEventContext); }
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice { int Activate(ref System.Guid id, int clsCtx, int activationParams, out IAudioEndpointVolume aev); }
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator { int f(); int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice endpoint); }
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumeratorComObject { }
public class KittVolume {
  public static void Set(float v) {
    var e = new MMDeviceEnumeratorComObject() as IMMDeviceEnumerator; IMMDevice d; e.GetDefaultAudioEndpoint(0, 1, out d);
    var id = typeof(IAudioEndpointVolume).GUID; IAudioEndpointVolume a; d.Activate(ref id, 23, 0, out a);
    a.SetMasterVolumeLevelScalar(v, System.Guid.Empty);
  }
}
'@
[KittVolume]::Set(__LEVEL__)
"""

_OUTPUT_PS = r"""
Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
[Guid("f8679f50-850a-41cf-9c72-430f290290c8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IPolicyConfig { int a(); int b(); int c(); int d(); int e(); int f(); int g(); int h(); int i(); int j();
  int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string id, int role); }
[ComImport, Guid("870af99c-171d-4f9e-af0d-e63df40c2bc9")] class CPolicyConfigClient { }
public class KittOutput { public static void Set(string id) { var p = new CPolicyConfigClient() as IPolicyConfig; p.SetDefaultEndpoint(id, 0); p.SetDefaultEndpoint(id, 1); p.SetDefaultEndpoint(id, 2); } }
'@
$q = "__NAME__"
$dev = Get-PnpDevice -Class AudioEndpoint -Status OK | Where-Object { $_.FriendlyName -like "*$q*" } | Select-Object -First 1
if (-not $dev) { exit 3 }
$guid = ($dev.InstanceId -split '\\')[-1]
[KittOutput]::Set("{0.0.0.00000000}.$guid")
"""

_BRIGHTNESS_PS = (
    "(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods)"
    ".WmiSetBrightness(1, __LEVEL__)"
)


def parse_percent(arg: str) -> int | None:
    match = re.search(r"-?\d+", arg or "")
    if not match:
        return None
    return max(0, min(100, int(match.group())))


def _run_ps(script: str) -> int:
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return proc.returncode


def _run_cmd(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return proc.returncode, proc.stdout.decode("utf-8", errors="replace")


def _suspend() -> None:
    ctypes.windll.powrprof.SetSuspendState(0, 0, 0)


class PcSettings:
    def __init__(
        self,
        run_ps: Callable[[str], int] = _run_ps,
        run_cmd: Callable[[list[str]], tuple[int, str]] = _run_cmd,
        suspend: Callable[[], None] = _suspend,
    ) -> None:
        self._ps = run_ps
        self._cmd = run_cmd
        self._suspend = suspend

    def describe(self, action: str) -> str:
        return {
            "sleep": t("bilgisayarı uyku moduna almak"),
            "shutdown": t("bilgisayarı bir dakika içinde kapatmak"),
            "restart": t("bilgisayarı bir dakika içinde yeniden başlatmak"),
        }.get(action, action)

    def run(self, action: str, arg: str = "") -> tuple[bool, str]:
        if action == "volume_set":
            level = parse_percent(arg)
            if level is None:
                return False, t("Ses seviyesini yüzde olarak söyle.")
            ok = self._ps(_VOLUME_PS.replace("__LEVEL__", f"{level / 100:.2f}")) == 0
            return ok, t("Ses yüzde {level}.", level=level) if ok else t("Ses seviyesini değiştiremedim.")
        if action == "brightness_set":
            level = parse_percent(arg)
            if level is None:
                return False, t("Parlaklığı yüzde olarak söyle.")
            ok = self._ps(_BRIGHTNESS_PS.replace("__LEVEL__", str(level))) == 0
            return ok, t("Parlaklık yüzde {level}.", level=level) if ok else t("Bu ekranın parlaklığını değiştiremiyorum.")
        if action == "audio_output":
            name = re.sub(r"[^\w\s\-()]", "", arg or "").strip()
            if not name:
                return False, t("Hangi ses çıkışına geçeyim?")
            code = self._ps(_OUTPUT_PS.replace("__NAME__", name))
            if code == 3:
                return False, t("{name} adında ses çıkışı bulamadım.", name=name)
            return code == 0, "" if code == 0 else t("Ses çıkışını değiştiremedim.")
        if action == "wifi_status":
            code, out = self._cmd(["netsh", "wlan", "show", "interfaces"])
            ssid = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.MULTILINE)
            if code != 0:
                return False, t("Wi-Fi durumunu okuyamadım.")
            return True, t("Wi-Fi bağlı: {ssid}.", ssid=ssid.group(1).strip()) if ssid else t("Wi-Fi bağlı değil.")
        if action == "wifi_off":
            code, _ = self._cmd(["netsh", "wlan", "disconnect"])
            return code == 0, "" if code == 0 else t("Wi-Fi bağlantısını kesemedim.")
        if action == "wifi_on":
            name = (arg or "").strip()
            if not name:
                return False, t("Hangi Wi-Fi ağına bağlanayım?")
            code, _ = self._cmd(["netsh", "wlan", "connect", f"name={name}"])
            return code == 0, "" if code == 0 else t("{name} ağına bağlanamadım.", name=name)
        if action == "sleep":
            self._suspend()
            return True, ""
        if action in ("shutdown", "restart"):
            flag = "/s" if action == "shutdown" else "/r"
            code, _ = self._cmd(["shutdown", flag, "/t", "60"])
            return code == 0, t("Bir dakika içinde. İptal için güç iptal de.") if code == 0 else t("Komut çalışmadı.")
        if action == "power_cancel":
            code, _ = self._cmd(["shutdown", "/a"])
            return code == 0, t("Kapatma iptal edildi.") if code == 0 else t("İptal edilecek kapatma yok.")
        return False, t("Bu ayarı tanımıyorum.")
