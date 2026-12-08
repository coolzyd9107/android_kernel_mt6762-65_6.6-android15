#!/usr/bin/env python3
"""Checks stage_modules.py against a synthetic build directory."""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stage_modules  # noqa: E402

BUILT = [
    "irq-mtk-sysirq", "nvmem-mtk-efuse", "clk-mtk-bf61", "pinctrl-mt6765-bf61",
    "mtk-pmic-wrap", "mt6397-core", "mt6357-regulator", "rtc-mt6397",
    "mtk-pmic-keys", "mtk-pm-domains", "mtk_wdt", "mtk-sd", "8250_mtk",
    "i2c-mt65xx", "mt6577_auxadc", "phy-mtk-tphy", "musb_hdrc", "mediatek_musb",
    "mtk-cmdq-mailbox", "mtk-mmsys", "mtk-smi", "mtk_iommu", "mtk-mutex",
    "phy-mtk-mipi-dsi-drv", "pwm-mtk-disp", "pwm_bl", "mediatek-drm",
    "mt6765_spm_gki", "mt6765-cpufreq", "mtk_thermal", "pvrsrvkm",
    "snd-soc-mt6357", "snd-soc-mt6765-afe", "snd-soc-mt6765-mt6357",
    "cfg80211", "wmt_drv", "connadp", "wlan_6765_axi", "wmt_wifi_chrdev",
    "bt_drv_connac1x",
]


def main():
    tmp = tempfile.mkdtemp(prefix="c4stage-")
    moddir = os.path.join(tmp, "modules")
    os.makedirs(moddir)
    for name in BUILT:
        with open(os.path.join(moddir, name + ".ko"), "wb") as fh:
            fh.write(b"KO" + name.encode())
    out = os.path.join(tmp, "stages")

    r = subprocess.run([sys.executable, os.path.join(HERE, "stage_modules.py"),
                        "--modules", moddir, "--out", out],
                       capture_output=True, text=True)
    print(r.stdout)
    if r.returncode != 0:
        print(r.stderr, file=sys.stderr)
        raise SystemExit("stage_modules failed")

    s1 = sorted(os.listdir(os.path.join(out, "stage1", "lib", "modules")))
    s2 = sorted(os.listdir(os.path.join(out, "stage2", "lib", "modules")))
    assert len(s1) == 28, s1          # 27 modules + modules.load
    assert len(s2) == 14, s2          # 13 modules + modules.load
    assert "wlan_drv_gen4m.ko" in s2 and "wlan_6765_axi.ko" not in s2
    assert "wmt_chrdev_wifi.ko" in s2 and "wmt_wifi_chrdev.ko" not in s2
    assert "panel-otm1282b.ko" not in s1  # board list is optional

    load1 = open(os.path.join(out, "stage1", "lib", "modules", "modules.load")).read().split()
    assert load1[0] == "irq-mtk-sysirq.ko" and load1[-1] == "mediatek-drm.ko", load1
    load2 = open(os.path.join(out, "stage2", "lib", "modules", "modules.load")).read().split()
    assert load2.index("wmt_drv.ko") < load2.index("wlan_drv_gen4m.ko")

    # a missing required module must be a hard failure
    os.unlink(os.path.join(moddir, "mtk-sd.ko"))
    r = subprocess.run([sys.executable, os.path.join(HERE, "stage_modules.py"),
                        "--modules", moddir, "--out", out],
                       capture_output=True, text=True)
    assert r.returncode != 0 and "mtk-sd.ko was not built" in (r.stdout + r.stderr), \
        (r.returncode, r.stdout, r.stderr)
    print("PASS required-module guard")

    # a missing optional (board) module must only warn
    r = subprocess.run([sys.executable, os.path.join(HERE, "stage_modules.py"),
                        "--modules", moddir, "--out", out, "--strict"],
                       capture_output=True, text=True)
    assert r.returncode != 0
    print("PASS --strict guard")

    shutil.rmtree(tmp, ignore_errors=True)
    print("\nALL STAGE CHECKS PASSED")


if __name__ == "__main__":
    main()
