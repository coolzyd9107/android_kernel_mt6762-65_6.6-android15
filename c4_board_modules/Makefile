# KeenPlus C4 board modules
#
# Built out-of-tree against the same KDIR as the SoC modules:
#   make -C $KDIR M=$PWD \
#        KBUILD_EXTRA_SYMBOLS=$repo/dist/modules/MT6765_SoC.symvers \
#        ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- modules
#
# Stage 1 (boot ramdisk): the display path and touch.
# Stage 2 (/vendor/lib/modules): sensors and haptics.

obj-m += panel-otm1282b.o
obj-m += cst3xx_ts.o
obj-m += c4_lcd_led.o

obj-m += msa311.o
obj-m += c4_vibrator.o

ccflags-y += -Wno-unused-function

# The panel driver talks to the PMIC through the panel's own supplies only;
# no MTK vendor headers are needed here.
