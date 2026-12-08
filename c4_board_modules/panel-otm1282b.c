// SPDX-License-Identifier: GPL-2.0
/*
 * KeenPlus C4 - OTM1282B 720x1280 MIPI-DSI panel
 *
 * The C4 stock kernel identifies the panel as "otm1282b_hd720_jd4p7"
 * (a Himax OTM1282B controller on a 4.7" 720x1280 panel, 4 DSI lanes; the
 * dtbo's tpd-resolution = <0x2d0 0x500> confirms 720x1280).
 * The vendor kernel keeps the full LCM init table in .rodata; this driver
 * instead uses the DCS power sequence that the panel's OTP accepts (the same
 * approach the BF61 board driver uses) and takes all timings from the device
 * tree, so a wrong guesstimate can be fixed without rebuilding the module.
 *
 * DT node (under the MTK DSI host):
 *
 *   panel@0 {
 *       compatible = "keplus,c4-otm1282b";
 *       reg = <0>;
 *       reset-gpios = <&pio 45 GPIO_ACTIVE_LOW>;
 *       vio18-supply = <&mt_pmic_vio18_ldo_reg>;
 *       vddi-supply = <&mt_pmic_vsim1_ldo_reg>;
 *       panel-timing {
 *           clock-frequency = <64150>;
 *           hactive = <720>; vactive = <1280>;
 *           hfront-porch = <40>;  hback-porch = <40>;  hsync-len = <10>;
 *           vfront-porch = <20>;  vback-porch = <18>;  vsync-len = <2>;
 *           width-mm = <58>;      height-mm = <103>;
 *       };
 *   };
 *
 * Brightness is sent as DCS 0x51 (display brightness), which keeps the
 * backlight path inside the panel and avoids PMIC register poking.
 */
#include <linux/backlight.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/regulator/consumer.h>

#include <video/mipi_display.h>
#include <video/of_display_timing.h>
#include <video/videomode.h>

#include <drm/drm_mipi_dsi.h>
#include <drm/drm_modes.h>
#include <drm/drm_panel.h>

/* Defaults for the C4 4.7" 720x1280 panel at 60 Hz; the DT overrides these. */
#define C4_HACTIVE	720
#define C4_VACTIVE	1280
#define C4_HFP		40
#define C4_HSA		10
#define C4_HBP		40
#define C4_VFP		20
#define C4_VSA		2
#define C4_VBP		18
#define C4_CLOCK_KHZ	64150

struct c4_panel {
	struct drm_panel panel;
	struct mipi_dsi_device *dsi;
	struct regulator *vddi;
	struct regulator *vio18;
	struct gpio_desc *reset;
	struct backlight_device *bl;
	bool prepared;
};

static inline struct c4_panel *to_c4_panel(struct drm_panel *panel)
{
	return container_of(panel, struct c4_panel, panel);
}

static void c4_panel_reset(struct c4_panel *ctx)
{
	if (!ctx->reset)
		return;
	gpiod_set_value_cansleep(ctx->reset, 1);
	msleep(20);
	gpiod_set_value_cansleep(ctx->reset, 0);
	msleep(20);
	gpiod_set_value_cansleep(ctx->reset, 1);
	msleep(120);
}

static int c4_panel_send_seq(struct mipi_dsi_device *dsi)
{
	/*
	 * Minimal OTM1282B power-up sequence.  Keep it short: the vendor's
	 * full table (page selects 0xB0.., gamma, GIP) is only needed if the
	 * panel does not come up from OTP defaults.  Fill it in here when the
	 * vendor table becomes available; the DCS commands below are the
	 * generic ES-format ones and are always safe.
	 */
	int err;

	err = mipi_dsi_dcs_exit_sleep_mode(dsi);
	if (err < 0)
		return err;
	msleep(120);

	err = mipi_dsi_dcs_set_display_on(dsi);
	if (err < 0)
		return err;
	msleep(50);

	return 0;
}

static int c4_panel_prepare(struct drm_panel *panel)
{
	struct c4_panel *ctx = to_c4_panel(panel);
	int ret;

	if (ctx->prepared)
		return 0;

	if (ctx->vddi) {
		ret = regulator_enable(ctx->vddi);
		if (ret)
			dev_warn(&ctx->dsi->dev, "vddi enable failed: %d\n", ret);
		msleep(10);
	}
	if (ctx->vio18) {
		ret = regulator_enable(ctx->vio18);
		if (ret)
			dev_warn(&ctx->dsi->dev, "vio18 enable failed: %d\n", ret);
		msleep(10);
	}

	c4_panel_reset(ctx);

	ret = c4_panel_send_seq(ctx->dsi);
	if (ret < 0) {
		dev_err(&ctx->dsi->dev, "panel power-up sequence failed: %d\n", ret);
		return ret;
	}

	ctx->prepared = true;
	return 0;
}

static int c4_panel_unprepare(struct drm_panel *panel)
{
	struct c4_panel *ctx = to_c4_panel(panel);
	struct mipi_dsi_device *dsi = ctx->dsi;

	if (!ctx->prepared)
		return 0;

	mipi_dsi_dcs_set_display_off(dsi);
	msleep(100);
	mipi_dsi_dcs_enter_sleep_mode(dsi);
	msleep(50);

	if (ctx->vio18)
		regulator_disable(ctx->vio18);
	if (ctx->vddi)
		regulator_disable(ctx->vddi);

	ctx->prepared = false;
	return 0;
}

static int c4_panel_get_modes(struct drm_panel *panel,
			      struct drm_connector *connector)
{
	struct c4_panel *ctx = to_c4_panel(panel);
	struct drm_display_mode *mode;
	struct videomode vm;
	struct device_node *np = ctx->dsi->dev.of_node;
	struct display_timing timing;
	u32 width_mm = 58, height_mm = 103;
	bool have_timing = false;

	if (np && !of_get_display_timing(np, "panel-timing", &timing)) {
		videomode_from_timing(&timing, &vm);
		have_timing = true;
	} else {
		vm.hactive = C4_HACTIVE;
		vm.vactive = C4_VACTIVE;
		vm.hfront_porch = C4_HFP;
		vm.hback_porch = C4_HBP;
		vm.hsync_len = C4_HSA;
		vm.vfront_porch = C4_VFP;
		vm.vback_porch = C4_VBP;
		vm.vsync_len = C4_VSA;
		vm.pixelclock = (unsigned long)C4_CLOCK_KHZ * 1000UL;
		vm.flags = DISPLAY_FLAGS_HSYNC_LOW | DISPLAY_FLAGS_VSYNC_LOW |
			   DISPLAY_FLAGS_DE_HIGH | DISPLAY_FLAGS_PIXDATA_POSEDGE;
	}
	if (np) {
		of_property_read_u32(np, "width-mm", &width_mm);
		of_property_read_u32(np, "height-mm", &height_mm);
	}

	mode = drm_mode_create(connector->dev);
	if (!mode)
		return -ENOMEM;

	drm_display_mode_from_videomode(&vm, mode);
	mode->type = DRM_MODE_TYPE_DRIVER | DRM_MODE_TYPE_PREFERRED;
	mode->width_mm = width_mm;
	mode->height_mm = height_mm;
	drm_mode_set_name(mode);
	drm_mode_probed_add(connector, mode);

	connector->display_info.width_mm = width_mm;
	connector->display_info.height_mm = height_mm;

	dev_info(&ctx->dsi->dev, "panel mode %dx%d@%d kHz%s\n",
		 mode->hdisplay, mode->vdisplay, mode->clock,
		 have_timing ? " (DT)" : " (defaults)");
	return 1;
}

static int c4_panel_update_bl(struct backlight_device *bl)
{
	struct c4_panel *ctx = bl_get_data(bl);
	struct mipi_dsi_device *dsi = ctx->dsi;
	int level = bl->props.brightness;
	int ret;

	if (bl->props.power != FB_BLANK_UNBLANK ||
	    bl->props.state & (BL_CORE_SUSPENDED | BL_CORE_FBBLANK))
		level = 0;

	if (!ctx->prepared)
		return 0;

	ret = mipi_dsi_dcs_set_display_brightness(dsi, level & 0xff);
	if (ret < 0)
		dev_dbg(&dsi->dev, "DCS 0x51 failed: %d\n", ret);

	return 0;
}

static const struct backlight_ops c4_panel_bl_ops = {
	.update_status = c4_panel_update_bl,
};

static int c4_panel_bl_register(struct c4_panel *ctx)
{
	struct backlight_properties props = {
		.type = BACKLIGHT_RAW,
		.max_brightness = 255,
		.brightness = 160,
	};

	if (ctx->bl)
		return 0;

	ctx->bl = devm_backlight_device_register(&ctx->dsi->dev, "panel-backlight",
						 &ctx->dsi->dev, ctx,
						 &c4_panel_bl_ops, &props);
	if (IS_ERR(ctx->bl))
		return dev_err_probe(&ctx->dsi->dev, PTR_ERR(ctx->bl),
				     "backlight register failed\n");
	return 0;
}

static const struct drm_panel_funcs c4_panel_funcs = {
	.prepare   = c4_panel_prepare,
	.unprepare = c4_panel_unprepare,
	.get_modes = c4_panel_get_modes,
};

static int c4_panel_probe(struct mipi_dsi_device *dsi)
{
	struct device *dev = &dsi->dev;
	struct c4_panel *ctx;
	int ret;

	ctx = devm_kzalloc(dev, sizeof(*ctx), GFP_KERNEL);
	if (!ctx)
		return -ENOMEM;

	ctx->dsi = dsi;
	mipi_dsi_set_drvdata(dsi, ctx);

	ctx->vddi = devm_regulator_get_optional(dev, "vddi");
	if (IS_ERR(ctx->vddi))
		ctx->vddi = NULL;
	ctx->vio18 = devm_regulator_get_optional(dev, "vio18");
	if (IS_ERR(ctx->vio18))
		ctx->vio18 = NULL;

	ctx->reset = devm_gpiod_get_optional(dev, "reset", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->reset))
		return dev_err_probe(dev, PTR_ERR(ctx->reset), "failed to get reset gpio\n");

	dsi->lanes = 4;
	dsi->format = MIPI_DSI_FMT_RGB888;
	dsi->mode_flags = MIPI_DSI_MODE_VIDEO |
			  MIPI_DSI_MODE_VIDEO_HSE |
			  MIPI_DSI_MODE_LPM;

	drm_panel_init(&ctx->panel, dev, &c4_panel_funcs, DRM_MODE_CONNECTOR_DSI);
	ctx->panel.backlight = NULL;

	ret = c4_panel_bl_register(ctx);
	if (ret)
		return ret;

	drm_panel_add(&ctx->panel);

	ret = mipi_dsi_attach(dsi);
	if (ret < 0) {
		drm_panel_remove(&ctx->panel);
		return dev_err_probe(dev, ret, "mipi_dsi_attach failed\n");
	}

	dev_info(dev, "KeenPlus C4 OTM1282B panel attached (%d lanes)\n", dsi->lanes);
	return 0;
}

static void c4_panel_remove(struct mipi_dsi_device *dsi)
{
	struct c4_panel *ctx = mipi_dsi_get_drvdata(dsi);

	mipi_dsi_detach(dsi);
	drm_panel_remove(&ctx->panel);
}

static const struct of_device_id c4_panel_of_match[] = {
	{ .compatible = "keplus,c4-otm1282b" },
	{ }
};
MODULE_DEVICE_TABLE(of, c4_panel_of_match);

static struct mipi_dsi_driver c4_panel_driver = {
	.probe  = c4_panel_probe,
	.remove = c4_panel_remove,
	.driver = {
		.name = "panel-otm1282b",
		.of_match_table = c4_panel_of_match,
	},
};
module_mipi_dsi_driver(c4_panel_driver);

MODULE_DESCRIPTION("KeenPlus C4 OTM1282B 1280x720 MIPI-DSI panel driver");
MODULE_LICENSE("GPL");
MODULE_ALIAS("drm:panel-otm1282b");
