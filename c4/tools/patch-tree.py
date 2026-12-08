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


if __name__ == "__main__":
    patch_pmu()
    patch_kernel_init()
    patch_inet6()
    print("all patches applied")
