// SPDX-License-Identifier: GPL-2.0
/*
 * KeenPlus C4 - /sys/class/leds/lcd-backlight bridge
 *
 * Android's lights HAL writes 0..255 to /sys/class/leds/lcd-backlight/brightness
 * (in addition to the AIDL/backlight path).  The panel driver registers the
 * real backlight device ("panel-backlight", DCS 0x51); this bridge forwards
 * the LED-class writes to it so both paths agree.
 */
#include <linux/backlight.h>
#include <linux/leds.h>
#include <linux/module.h>

#define C4_BL_NAME "panel-backlight"

static struct led_classdev c4_lcd_led;

static void c4_lcd_led_set(struct led_classdev *cdev,
			   enum led_brightness value)
{
	struct backlight_device *bd;
	int max_bl, target;

	bd = backlight_device_get_by_name(C4_BL_NAME);
	if (!bd)
		return;

	max_bl = bd->props.max_brightness;
	if (max_bl <= 0)
		max_bl = 255;

	if (value == 0)
		target = 0;
	else
		target = (value * max_bl + 127) / 255;
	if (value > 0 && target == 0)
		target = 1;
	if (target > max_bl)
		target = max_bl;

	bd->props.brightness = target;
	bd->props.power = (target == 0) ? FB_BLANK_POWERDOWN : FB_BLANK_UNBLANK;
	backlight_update_status(bd);
	put_device(&bd->dev);
}

static int __init c4_lcd_led_init(void)
{
	c4_lcd_led.name = "lcd-backlight";
	c4_lcd_led.max_brightness = 255;
	c4_lcd_led.brightness = 160;
	c4_lcd_led.brightness_set = c4_lcd_led_set;
	return led_classdev_register(NULL, &c4_lcd_led);
}

static void __exit c4_lcd_led_exit(void)
{
	led_classdev_unregister(&c4_lcd_led);
}

late_initcall(c4_lcd_led_init);
module_exit(c4_lcd_led_exit);

MODULE_DESCRIPTION("KeenPlus C4 lcd-backlight LED class bridge");
MODULE_LICENSE("GPL");
