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


if __name__ == "__main__":
    patch_pmu()
    patch_kernel_init()
    patch_inet6()
    patch_igmp6()
    patch_watchdog_kconfig()
    print("all patches applied")
