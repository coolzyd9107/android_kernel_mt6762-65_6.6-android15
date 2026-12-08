// SPDX-License-Identifier: GPL-2.0
/*
 * KeenPlus C4 - PMIC (MT6357) regulator vibrator
 *
 * The C4 board DT (dtbo fragment@1) carries:
 *
 *   vibrator@0 {
 *       compatible = "mediatek,vibrator";
 *       vib_timer = <25>; vib_limit = <9>; vib_vol = <9>;
 *   };
 *
 * MTK's 4.19 driver drove a PMIC rail through the regulator API and exposed
 * /sys/class/timed_output/vibrator/enable, which is what
 * android.hardware.vibrator-service.mediatek opens.  This is the 6.6 module
 * that provides the same node for the same DT node.
 *
 * The supply is looked up as "vibr" (MTK naming); add vibr-supply to the DT
 * node when the board wires a dedicated rail.
 */
#include <linux/device.h>
#include <linux/leds.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/regulator/consumer.h>
#include <linux/workqueue.h>

#define C4_VIB_MAX_MS	5000

struct c4_vibrator {
	struct device *dev;
	struct class *cls;
	struct device *sysfs_dev;
	struct led_classdev led;
	struct regulator *supply;
	struct delayed_work off_work;
	int max_ms;
	bool enabled;
};

static struct c4_vibrator *c4_vib;

static void c4_vib_off(struct work_struct *work)
{
	struct c4_vibrator *vib = container_of(to_delayed_work(work),
					       struct c4_vibrator, off_work);

	if (vib->supply && vib->enabled) {
		regulator_disable(vib->supply);
		vib->enabled = false;
	}
}

static void c4_vib_run(struct c4_vibrator *vib, unsigned int ms)
{
	cancel_delayed_work_sync(&vib->off_work);

	if (!ms) {
		if (vib->supply && vib->enabled) {
			regulator_disable(vib->supply);
			vib->enabled = false;
		}
		return;
	}

	if (ms > vib->max_ms)
		ms = vib->max_ms;

	if (vib->supply && !vib->enabled) {
		if (regulator_enable(vib->supply))
			dev_warn(vib->dev, "failed to enable vibrator supply\n");
		else
			vib->enabled = true;
	}

	schedule_delayed_work(&vib->off_work, msecs_to_jiffies(ms));
}

static ssize_t enable_show(struct device *dev, struct device_attribute *attr,
			   char *buf)
{
	unsigned long remaining = 0;

	if (c4_vib && c4_vib->enabled)
		remaining = jiffies_to_msecs(c4_vib->off_work.timer.expires -
					     jiffies);
	return sysfs_emit(buf, "%lu\n", remaining);
}

static ssize_t enable_store(struct device *dev, struct device_attribute *attr,
			    const char *buf, size_t count)
{
	unsigned int ms;
	int ret;

	ret = kstrtouint(buf, 10, &ms);
	if (ret)
		return ret;
	if (c4_vib)
		c4_vib_run(c4_vib, ms);
	return count;
}

static DEVICE_ATTR_RW(enable);

static void c4_vib_led_set(struct led_classdev *cdev,
			   enum led_brightness value)
{
	struct c4_vibrator *vib = container_of(cdev, struct c4_vibrator, led);

	/* MTK's led-class vibrator writes the duration in ms as brightness */
	c4_vib_run(vib, value);
}

static int c4_vibrator_probe(struct platform_device *pdev)
{
	struct c4_vibrator *vib;
	u32 max_ms = 0;
	int ret;

	vib = devm_kzalloc(&pdev->dev, sizeof(*vib), GFP_KERNEL);
	if (!vib)
		return -ENOMEM;

	vib->dev = &pdev->dev;
	vib->max_ms = C4_VIB_MAX_MS;
	INIT_DELAYED_WORK(&vib->off_work, c4_vib_off);

	if (!of_property_read_u32(pdev->dev.of_node, "vib-timer", &max_ms) && max_ms)
		vib->max_ms = max_ms * 100;	/* MTK counts 100ms units */
	if (!of_property_read_u32(pdev->dev.of_node, "vib_timer", &max_ms) && max_ms)
		vib->max_ms = max_ms * 100;

	vib->supply = devm_regulator_get_optional(&pdev->dev, "vibr");
	if (IS_ERR(vib->supply)) {
		dev_warn(&pdev->dev,
			 "no 'vibr' supply: the timed_output node is registered but "
			 "the motor will not move (add vibr-supply to the DT)\n");
		vib->supply = NULL;
	}

	vib->cls = class_create("timed_output");
	if (IS_ERR(vib->cls))
		return PTR_ERR(vib->cls);

	vib->sysfs_dev = device_create(vib->cls, NULL, MKDEV(0, 0), NULL, "vibrator");
	if (IS_ERR(vib->sysfs_dev)) {
		ret = PTR_ERR(vib->sysfs_dev);
		class_destroy(vib->cls);
		return ret;
	}

	ret = device_create_file(vib->sysfs_dev, &dev_attr_enable);
	if (ret) {
		device_destroy(vib->cls, MKDEV(0, 0));
		class_destroy(vib->cls);
		return ret;
	}

	platform_set_drvdata(pdev, vib);
	c4_vib = vib;

	/* The stock C4 kernel exposes /sys/class/leds/vibrator (the MTK led-class
	 * vibrator); android.hardware.vibrator-service.mediatek knows both paths,
	 * and this keeps the port bit-compatible with the stock userspace. */
	vib->led.name = "vibrator";
	vib->led.max_brightness = 255;
	vib->led.brightness_set = c4_vib_led_set;
	ret = led_classdev_register(&pdev->dev, &vib->led);
	if (ret)
		dev_warn(&pdev->dev, "led-class vibrator registration failed: %d\n", ret);

	dev_info(&pdev->dev, "vibrator ready (max %d ms, supply %s)\n",
		 vib->max_ms, vib->supply ? "yes" : "no");
	return 0;
}

static int c4_vibrator_remove(struct platform_device *pdev)
{
	struct c4_vibrator *vib = platform_get_drvdata(pdev);

	cancel_delayed_work_sync(&vib->off_work);
	if (vib->supply && vib->enabled)
		regulator_disable(vib->supply);

	if (vib->led.dev)
		led_classdev_unregister(&vib->led);
	device_remove_file(vib->sysfs_dev, &dev_attr_enable);
	device_destroy(vib->cls, MKDEV(0, 0));
	class_destroy(vib->cls);
	c4_vib = NULL;
	return 0;
}

static const struct of_device_id c4_vibrator_of_match[] = {
	{ .compatible = "mediatek,vibrator" },
	{ }
};
MODULE_DEVICE_TABLE(of, c4_vibrator_of_match);

static struct platform_driver c4_vibrator_driver = {
	.probe = c4_vibrator_probe,
	.remove = c4_vibrator_remove,
	.driver = {
		.name = "c4_vibrator",
		.of_match_table = c4_vibrator_of_match,
	},
};
module_platform_driver(c4_vibrator_driver);

MODULE_DESCRIPTION("KeenPlus C4 PMIC timed-output vibrator");
MODULE_LICENSE("GPL");
