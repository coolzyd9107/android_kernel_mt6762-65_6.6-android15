"""Apply all C4 bring-up patches to the local ACK tree (for fast local builds).

Same edits the CI workflow applies:
  * armv8_pmu_driver_init() -> no-op
  * pr_info markers between the steps of kernel_init()
  * initcall trace printed at KERN_INFO instead of KERN_DEBUG
  * pr_info after each step of inet6_init()
"""
import pathlib
import sys

ROOT = pathlib.Path.home() / "ack-6.6"


def patch_pmu() -> None:
    p = ROOT / "drivers/perf/arm_pmuv3.c"
    src = p.read_text()
    new = (
        "static int __init armv8_pmu_driver_init(void)\n"
        "{\n"
        "\t/* C4 bring-up: this board hangs in the PMU init. */\n"
        "\t(void)&armv8_pmu_driver;\n"
        "\treturn -ENODEV;\n"
        "}\n"
    )
    import re
    src2, n = re.subn(
        r"static int __init armv8_pmu_driver_init\(void\)\n\{.*?\n\}\n",
        new, src, count=1, flags=re.S)
    if n != 1:
        raise SystemExit("pmu anchor not found")
    p.write_text(src2)
    print("pmu: neutralised")


def patch_kernel_init() -> None:
    p = ROOT / "init/main.c"
    src = p.read_text()
    edits = [
        ("\tkernel_init_freeable();\n", "C4 kernel_init_freeable_returned"),
        ("\tasync_synchronize_full();\n\n\tsystem_state = SYSTEM_FREEING_INITMEM;",
         "C4 async_synchronize_full_done"),
        ("\tfree_initmem();\n\tmark_readonly();", "C4 after_free_initmem"),
        ("\tmark_readonly();\n\n\t/*\n\t * Kernel mappings are now finalized",
         "C4 after_mark_readonly"),
        ("\tpti_finalize();\n\n\tsystem_state = SYSTEM_RUNNING;", "C4 after_pti_finalize"),
        ("\trcu_end_inkernel_boot();\n\n\tdo_sysctl_args();",
         "C4 after_rcu_end_inkernel_boot"),
        ("\tdo_sysctl_args();\n\n\tif (ramdisk_execute_command) {", "C4 after_do_sysctl_args"),
    ]
    for anchor, name in edits:
        if src.count(anchor) != 1:
            raise SystemExit(f"kernel_init anchor not unique: {name}")
        first = anchor.split("\n")[0] + "\n"
        src = src.replace(anchor, first + f'\tpr_info("{name}\\n");\n' + anchor[len(first):], 1)
    print(f"kernel_init: {len(edits)} markers")

    for old, new in (
        ('printk(KERN_DEBUG "calling  %pS', 'printk(KERN_INFO "calling  %pS'),
        ('printk(KERN_DEBUG "initcall %pS returned', 'printk(KERN_INFO "initcall %pS returned'),
    ):
        if src.count(old) != 1:
            raise SystemExit(f"initcall trace anchor not unique: {old!r}")
        src = src.replace(old, new, 1)
    print("initcall trace: KERN_INFO")
    p.write_text(src)


def patch_inet6() -> None:
    p = ROOT / "net/ipv6/af_inet6.c"
    src = p.read_text()
    steps = [
        ("register_pernet_subsys(&inet6_net_ops)", "pernet"),
        ("ip6_mr_init()", "ip6_mr"),
        ("icmpv6_init()", "icmpv6"),
        ("ndisc_init()", "ndisc"),
        ("igmp6_init()", "igmp6"),
        ("ipv6_netfilter_init()", "netfilter"),
        ("ip6_route_init()", "ip6_route"),
        ("ndisc_late_init()", "ndisc_late"),
        ("ip6_flowlabel_init()", "flowlabel"),
        ("ipv6_anycast_init()", "anycast"),
        ("addrconf_init()", "addrconf"),
        ("ipv6_exthdrs_init()", "exthdrs"),
        ("ipv6_frag_init()", "frag"),
        ("udpv6_init()", "udpv6"),
        ("tcpv6_init()", "tcpv6"),
        ("ipv6_packet_init()", "packet"),
        ("pingv6_init()", "pingv6"),
        ("igmp6_late_init()", "igmp6_late"),
        ("ipv6_sysctl_register()", "sysctl"),
    ]
    for call, name in steps:
        anchor = f"\terr = {call};\n"
        if src.count(anchor) != 1:
            raise SystemExit(f"inet6 anchor not unique: {call}")
        src = src.replace(anchor, anchor + f'\tpr_info("C4 inet6_{name} ok\\n");\n', 1)
    print(f"inet6: {len(steps)} markers")
    p.write_text(src)


def patch_igmp6() -> None:
    """The inet6 trace showed inet6_ndisc ok but no inet6_igmp6 ok."""
    p = ROOT / "net/ipv6/mcast.c"
    src = p.read_text()
    marks = [
        # in igmp6_net_init()
        ("\tinet6_sk(net->ipv6.igmp_sk)->hop_limit = 1;\n",
         "C4 igmp6_sk1 ok"),
        ("\terr = igmp6_proc_init(net);\n", "C4 igmp6_sk2 ok"),
        ("\treturn 0;\n\nout_sock_create_autojoin:\n", "C4 igmp6_proc ok"),
        # in igmp6_init()
        ("\tmld_wq = create_workqueue(\"mld\");\n", "C4 igmp6_pernet ok"),
        ("\treturn err;\n}\n\nint __init igmp6_late_init(void)\n", "C4 igmp6_wq ok"),
    ]
    for anchor, name in marks:
        if src.count(anchor) != 1:
            raise SystemExit(f"igmp6 anchor not unique: {name} ({src.count(anchor)})")
        src = src.replace(anchor, f'\tpr_info("{name}\\n");\n' + anchor, 1)
    print(f"igmp6: {len(marks)} markers")
    p.write_text(src)


def patch_watchdog_kconfig() -> None:
    """Allow the MTK watchdog driver to be built for arm64.

    drivers/watchdog/Kconfig gates MEDIATEK_WATCHDOG on ARCH_MEDIATEK, which is
    32-bit only, so the driver never gets built for this board even though the
    DT (LK's copy) has a "mediatek,mt6589-wdt" node.  Without it nothing
    extends or disables the watchdog LK armed before jumping to the kernel, and
    the board resets a couple of seconds into every boot.
    """
    p = ROOT / "drivers/watchdog/Kconfig"
    src = p.read_text()
    old = ('config MEDIATEK_WATCHDOG\n'
           '\ttristate "Mediatek SoCs watchdog support"\n'
           '\tdepends on ARCH_MEDIATEK || COMPILE_TEST\n')
    new = ('config MEDIATEK_WATCHDOG\n'
           '\ttristate "Mediatek SoCs watchdog support"\n'
           '\tdepends on ARCH_MEDIATEK || ARM64 || COMPILE_TEST\n')
    if src.count(old) != 1:
        raise SystemExit(f"MEDIATEK_WATCHDOG Kconfig anchor not found ({src.count(old)})")
    p.write_text(src.replace(old, new, 1))
    print("watchdog: MEDIATEK_WATCHDOG allowed on arm64")


def patch_watchdog_off() -> None:
    """Disable the watchdog LK armed, very early, without relying on probe.

    The toprgu node lists "mediatek,mt6765-wdt", "mediatek,mt6589-wdt",
    "mediatek,toprgu", "syscon", "simple-mfd", so the syscon driver usually
    claims the device first and mtk_wdt never probes (no "Watchdog enabled"
    line in the log).  Unexplained resets stop the boot before we can read the
    console, so clear WDT_MODE_EN from an arch_initcall instead.
    """
    p = ROOT / "drivers/watchdog/mtk_wdt.c"
    src = p.read_text()
    snippet = '''
/*
 * C4 bring-up: LK arms the watchdog before jumping to the kernel and nothing in
 * this kernel extends it (the toprgu device is usually claimed by syscon, so
 * mtk_wdt never probes).  Clear WDT_MODE_EN early so the board stops resetting
 * in the middle of the console log.
 */
static int __init c4_wdt_disable_early(void)
{
\tvoid __iomem *base = ioremap(0x10007000, 0x1000);
\tu32 reg;

\tif (!base)
\t\treturn 0;
\treg = readl(base + WDT_MODE);
\tif (reg & WDT_MODE_EN) {
\t\treg &= ~WDT_MODE_EN;
\t\treg |= WDT_MODE_KEY;
\t\twritel(reg, base + WDT_MODE);
\t}
\tiounmap(base);
\tpr_info("C4: MTK watchdog disabled at boot (WDT_MODE was 0x%08x)\\n", reg);
\treturn 0;
}
arch_initcall(c4_wdt_disable_early);
'''
    if "c4_wdt_disable_early" in src:
        print("watchdog: early disable already present")
        return
    anchor = "module_param(nowayout, bool, 0);\n"
    if src.count(anchor) != 1:
        raise SystemExit(f"mtk_wdt.c anchor not found ({src.count(anchor)})")
    p.write_text(src.replace(anchor, snippet + "\n" + anchor, 1))
    print("watchdog: early disable initcall added")


def patch_stack_dumper() -> None:
    """Dump PID 1's stack from a separate kthread a couple of seconds in.

    Nothing else reports: no oops, no soft lockup, no hung-task line (even with
    a 2 s timeout), yet the async initramfs thread keeps running after init
    stalls, so the scheduler is alive.  A plain kthread can call
    sched_show_task(pid 1) and write the stack into the console log.
    """
    p = ROOT / "init/main.c"
    src = p.read_text()
    if "c4_stack_dump_thread" in src:
        print("stack dumper: already present")
        return

    anchor = "#include <linux/rcupdate.h>\n"
    if src.count(anchor) != 1:
        raise SystemExit(f"main.c include anchor not unique ({src.count(anchor)})")
    src = src.replace(
        anchor,
        anchor + "#include <linux/kthread.h>\n"
                 "#include <linux/pid.h>\n"
                 "#include <linux/sched/debug.h>\n",
        1)

    snippet = '''
/*
 * C4 bring-up: the boot stalls before userspace and no detector reports it
 * (no oops, no lockup, no hung-task line) while other threads keep running, so
 * dump the init task's stack from a separate kthread and let it land in the
 * console log.
 */
static int c4_stack_dump_thread(void *unused)
{
\tstruct task_struct *p;

\tssleep(2);
\trcu_read_lock();
\tp = find_task_by_vpid(1);
\tif (p) {
\t\tpr_info("C4: PID 1 stack dump follows\\n");
\t\tsched_show_task(p);
\t} else {
\t\tpr_info("C4: PID 1 not found\\n");
\t}
\trcu_read_unlock();
\tpr_info("C4: stack dump done\\n");
\treturn 0;
}

static int __init c4_stack_dump_start(void)
{
\tkthread_run(c4_stack_dump_thread, NULL, "c4dump");
\treturn 0;
}
core_initcall(c4_stack_dump_start);
'''
    p.write_text(src + snippet)
    print("stack dumper: kthread added (2 s)")


def patch_console_setup() -> None:
    """Ignore the console=tty0 / console=ttyS0 LK adds.

    C4's LK cmdline carries "console=tty0 console=ttyS0,921600n1" on top of
    console=ttynull.  This kernel has no display driver (so no fbcon) and the
    MTK UART is not driven by 8250_mtk here; a preferred console that binds to
    a half-working backend can wedge the whole console path, which would explain
    why every printk (including the hung-task and stack-dump reports) stops
    while the machine keeps running.
    """
    p = ROOT / "kernel/printk/printk.c"
    src = p.read_text()
    if "C4: drop the LK consoles" in src:
        print("console: already patched")
        return
    anchor = ("static int __init console_setup(char *str)\n"
              "{\n"
              "\tchar buf[sizeof(console_cmdline[0].name) + 4]; /* 4 for \"ttyS\" */\n")
    if src.count(anchor) != 1:
        raise SystemExit(f"console_setup anchor not unique ({src.count(anchor)})")
    patched = anchor.replace(
        "{\n",
        "{\n"
        "\t/* C4: drop the LK consoles; only ttynull/ramoops are reliable. */\n"
        "\tif (!strncmp(str, \"ttyS\", 4) || !strncmp(str, \"tty0\", 4))\n"
        "\t\treturn 1;\n", 1)
    p.write_text(src.replace(anchor, patched, 1))
    print("console: tty0/ttyS0 ignored")


def patch_single_cpu() -> None:
    """Optionally skip secondary CPU bringup (C4_SINGLE_CPU=1).

    The freeze happens at a point that depends on how fast the boot runs, and
    LK's cmdline pins maxcpus=8 (an early_param, so it cannot be overridden via
    bootconfig).  Running on CPU0 only tells us whether the problem is SMP (RCU
    grace periods, IPIs, cpu-hotplug locks) or not.
    """
    import os

    if os.environ.get("C4_SINGLE_CPU", "0") != "1":
        print("single cpu: skipped (set C4_SINGLE_CPU=1 to enable)")
        return

    p = ROOT / "kernel/smp.c"
    src = p.read_text()
    if "C4: skipping secondary CPU bringup" in src:
        print("single cpu: already patched")
        return
    anchor = ("\tpr_info(\"Bringing up secondary CPUs ...\\n\");\n"
              "\n"
              "\tbringup_nonboot_cpus(setup_max_cpus);\n")
    if src.count(anchor) != 1:
        raise SystemExit(f"smp_init anchor not unique ({src.count(anchor)})")
    new = ("\tpr_info(\"C4: skipping secondary CPU bringup (single CPU mode)\\n\");\n"
           "\t/* bringup_nonboot_cpus(setup_max_cpus); */\n")
    p.write_text(src.replace(anchor, new, 1))
    print("single cpu: secondaries will stay offline")


def patch_setlocalversion() -> None:
    """Stop setlocalversion from appending "+" to the release string.

    A patched (dirty) tree makes scripts/setlocalversion print "+", so
    kernel.release becomes "...-android15-8-g<sha>-4k+".  The CI-built modules
    carry the clean vermagic "...-4k SMP preempt ..." and would be rejected by
    the vermagic check, which is exactly what kept mtk-sd from loading (and
    first-stage init waiting for block devices).
    """
    p = ROOT / "scripts/setlocalversion"
    if not p.exists():
        raise SystemExit("scripts/setlocalversion missing")
    p.write_text("#!/bin/sh\n"
                 "# C4: keep the release string identical to the CI build\n"
                 "exit 0\n")
    p.chmod(0o755)
    print("setlocalversion: neutralised (release has no '+' suffix)")


def patch_no_wfi() -> None:
    """Never execute WFI (C4_NO_WFI=1).

    Everything we have seen fits a machine that freezes the moment its last CPU
    goes idle: with 8 CPUs the log dies at ~0.5 s, with 1 CPU it reaches
    first-stage init and then stops exactly when init blocks waiting for
    uevents - and the stack dumper, hung-task detector and timers all go quiet
    together.  Replacing the WFI with a spin keeps every CPU awake; if the boot
    then keeps running, the idle entry (PSCI/WFI handshake with the ATF) is the
    culprit.
    """
    import os

    if os.environ.get("C4_NO_WFI", "0") != "1":
        print("no-wfi: skipped (set C4_NO_WFI=1 to enable)")
        return

    p = ROOT / "arch/arm64/kernel/idle.c"
    src = p.read_text()
    if "C4: WFI replaced" in src:
        print("no-wfi: already patched")
        return
    anchor = ("void noinstr arch_cpu_idle(void)\n"
              "{\n")
    if src.count(anchor) != 1:
        raise SystemExit(f"arch_cpu_idle anchor not unique ({src.count(anchor)})")
    new = (anchor +
           "\t/* C4: WFI replaced by a spin; see patch-tree.py */\n"
           "\tlocal_irq_enable();\n"
           "\treturn;\n")
    p.write_text(src.replace(anchor, new, 1))
    print("no-wfi: arch_cpu_idle() spins instead of WFI")


def patch_vendor_mtk_sd() -> None:
    """Use the vendor mtk-sd driver as a built-in (C4_VENDOR_MMC_SRC=<path>).

    The in-tree mtk-sd has no MT6765 support at all (its match table stops at
    mt8183), and Android's first-stage module loader refuses to load our .ko
    modules ("LoadWithAliases was unable to load mtk_sd"), so eMMC never shows
    up and init waits for block devices forever.  Compiling the vendor driver
    in removes both problems at once.
    """
    import os
    import shutil

    src = os.environ.get("C4_VENDOR_MMC_SRC", "")
    if not src:
        print("vendor mtk-sd: skipped (set C4_VENDOR_MMC_SRC to the .c file)")
        return
    if not os.path.exists(src):
        raise SystemExit(f"vendor mtk-sd source not found: {src}")
    dst = ROOT / "drivers/mmc/host/mtk-sd.c"
    shutil.copyfile(src, dst)
    print(f"vendor mtk-sd: installed from {os.path.basename(src)} "
          f"({os.path.getsize(dst)} bytes)")


if __name__ == "__main__":
    patch_pmu()
    patch_kernel_init()
    patch_inet6()
    patch_igmp6()
    patch_watchdog_kconfig()
    patch_stack_dumper()
    patch_console_setup()
    patch_single_cpu()
    patch_no_wfi()
    patch_vendor_mtk_sd()
    # patch_watchdog_off() is deliberately not used: with no MTK clock drivers in
    # the kernel, touching the TOPRGU registers appears to reset (or fault) the
    # SoC immediately - the build that did it produced no console record at all.
    print("all patches applied")
