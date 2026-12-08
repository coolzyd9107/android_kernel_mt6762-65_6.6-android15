// SPDX-License-Identifier: GPL-2.0-only
/*
 * KeenPlus C4 - Hynitron CST3xx I2C touchscreen
 *
 * The C4 stock kernel carries "Hynitron_MTK_CST3XX_Driver_V1.2_20190717" and
 * the board DT places the controller on i2c0 at address 0x5d.  The protocol
 * below is the one documented by the upstream hynitron_cstxxx driver
 * (Chris Morgan, 2022): 16-bit little-endian register addresses, a 28-byte
 * touch report at 0x00d0 that must be closed with the 3-byte command
 * 0xab00d0, and per-point packing as implemented in c4_parse_report().
 *
 * The bootloader already powers the controller and leaves it in run mode, so
 * by default this driver does not reset it (a reset would also wipe the
 * firmware-loaded configuration the LK applied).  Set "hynitron,reset-on-probe"
 * when the panel/LCM reset line is shared and a reset is required.
 */
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/i2c.h>
#include <linux/input.h>
#include <linux/input/mt.h>
#include <linux/input/touchscreen.h>
#include <linux/interrupt.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/regulator/consumer.h>
#include <linux/unaligned.h>

#define CST3XX_MAX_POINTS	5
#define CST3XX_REPORT_LEN	28

#define CST3XX_TOUCH_DATA_PART_REG	0x00d0
#define CST3XX_TOUCH_DATA_STOP_CMD	0xab00d0
#define CST3XX_TOUCH_DATA_CHK_VAL	0xab
#define CST3XX_TOUCH_DATA_TOUCH_VAL	0x03
#define CST3XX_TOUCH_COUNT_MASK		GENMASK(6, 0)

struct c4_ts {
	struct i2c_client *client;
	struct input_dev *input;
	struct touchscreen_properties prop;
	struct gpio_desc *reset;
	struct regulator *vdd;
	struct mutex lock;
};

static int c4_ts_read(struct c4_ts *ts, u16 reg, u8 *val, u16 len)
{
	__le16 addr = cpu_to_le16(reg);
	struct i2c_msg msgs[] = {
		{ .addr = ts->client->addr, .flags = 0, .len = 2, .buf = (u8 *)&addr },
		{ .addr = ts->client->addr, .flags = I2C_M_RD, .len = len, .buf = val },
	};
	int ret;

	ret = i2c_transfer(ts->client->adapter, msgs, ARRAY_SIZE(msgs));
	return ret == ARRAY_SIZE(msgs) ? 0 : (ret < 0 ? ret : -EIO);
}

static int c4_ts_write_cmd(struct c4_ts *ts, u32 cmd)
{
	u8 buf[3];

	put_unaligned_le24(cmd, buf);
	return i2c_master_send(ts->client, buf, 3) == 3 ? 0 : -EIO;
}

static void c4_ts_report_point(struct c4_ts *ts, u8 id, unsigned int x,
			       unsigned int y, u8 w)
{
	input_mt_slot(ts->input, id);
	input_mt_report_slot_state(ts->input, MT_TOOL_FINGER, true);
	touchscreen_report_pos(ts->input, &ts->prop, x, y, true);
	input_report_abs(ts->input, ABS_MT_TOUCH_MAJOR, w);
}

static void c4_ts_parse(struct c4_ts *ts, const u8 *buf)
{
	unsigned int touch_cnt = buf[5] & CST3XX_TOUCH_COUNT_MASK;
	unsigned int idx = 0;
	unsigned int i;

	if (touch_cnt > CST3XX_MAX_POINTS)
		return;

	/* The check byte of the last slot must close the report. */
	if (touch_cnt > 1 && buf[touch_cnt * 5 + 2] != CST3XX_TOUCH_DATA_CHK_VAL)
		return;

	for (i = 0; i < touch_cnt; i++) {
		unsigned int x = (buf[idx + 1] << 4) | ((buf[idx + 3] >> 4) & 0x0f);
		unsigned int y = (buf[idx + 2] << 4) | (buf[idx + 3] & 0x0f);
		u8 w = buf[idx + 4] >> 3;
		u8 sw = (buf[idx] & 0x0f) >> 1;
		u8 id = (buf[idx] >> 4) & 0x0f;

		if (id >= CST3XX_MAX_POINTS)
			return;

		/* 0 means "no touch", 0x03 means "touch" */
		if (sw == CST3XX_TOUCH_DATA_TOUCH_VAL)
			c4_ts_report_point(ts, id, x, y, w);

		idx += 5;
		if (i == 0)
			idx += 2;	/* two status bytes after point 1 */
	}

	input_mt_sync_frame(ts->input);
	input_sync(ts->input);
}

static irqreturn_t c4_ts_irq(int irq, void *dev_id)
{
	struct c4_ts *ts = dev_id;
	u8 buf[CST3XX_REPORT_LEN];
	int ret;

	mutex_lock(&ts->lock);
	ret = c4_ts_read(ts, CST3XX_TOUCH_DATA_PART_REG, buf, sizeof(buf));
	if (ret) {
		mutex_unlock(&ts->lock);
		return IRQ_HANDLED;
	}

	if (buf[6] != CST3XX_TOUCH_DATA_CHK_VAL ||
	    buf[0] == CST3XX_TOUCH_DATA_CHK_VAL) {
		mutex_unlock(&ts->lock);
		return IRQ_HANDLED;
	}

	c4_ts_write_cmd(ts, CST3XX_TOUCH_DATA_STOP_CMD);
	mutex_unlock(&ts->lock);

	c4_ts_parse(ts, buf);
	return IRQ_HANDLED;
}

static void c4_ts_reset(struct c4_ts *ts)
{
	if (!ts->reset)
		return;
	gpiod_set_value_cansleep(ts->reset, 1);
	msleep(20);
	gpiod_set_value_cansleep(ts->reset, 0);
	msleep(60);
}

static int c4_ts_probe(struct i2c_client *client)
{
	struct c4_ts *ts;
	int ret;

	ts = devm_kzalloc(&client->dev, sizeof(*ts), GFP_KERNEL);
	if (!ts)
		return -ENOMEM;

	ts->client = client;
	mutex_init(&ts->lock);
	i2c_set_clientdata(client, ts);

	ts->vdd = devm_regulator_get_optional(&client->dev, "vdd");
	if (!IS_ERR(ts->vdd)) {
		ret = regulator_enable(ts->vdd);
		if (ret)
			dev_warn(&client->dev, "vdd enable failed: %d\n", ret);
	} else {
		ts->vdd = NULL;
	}

	ts->reset = devm_gpiod_get_optional(&client->dev, "reset", GPIOD_OUT_LOW);
	if (IS_ERR(ts->reset))
		return dev_err_probe(&client->dev, PTR_ERR(ts->reset),
				     "failed to get reset gpio\n");
	if (ts->reset && device_property_read_bool(&client->dev,
						   "hynitron,reset-on-probe"))
		c4_ts_reset(ts);

	ts->input = devm_input_allocate_device(&client->dev);
	if (!ts->input)
		return -ENOMEM;

	ts->input->name = "cst3xx_ts";
	ts->input->phys = "input/ts";
	ts->input->id.bustype = BUS_I2C;
	ts->input->dev.parent = &client->dev;

	input_set_capability(ts->input, EV_ABS, ABS_MT_POSITION_X);
	input_set_capability(ts->input, EV_ABS, ABS_MT_POSITION_Y);
	input_set_abs_params(ts->input, ABS_MT_TOUCH_MAJOR, 0, 255, 0, 0);

	touchscreen_parse_properties(ts->input, true, &ts->prop);
	if (!ts->prop.max_x || !ts->prop.max_y) {
		dev_warn(&client->dev,
			 "no touchscreen-size-x/y in DT, using 1280x720\n");
		ts->prop.max_x = 1279;
		ts->prop.max_y = 719;
		input_abs_set_max(ts->input, ABS_MT_POSITION_X, ts->prop.max_x);
		input_abs_set_max(ts->input, ABS_MT_POSITION_Y, ts->prop.max_y);
	}

	ret = input_mt_init_slots(ts->input, CST3XX_MAX_POINTS,
				  INPUT_MT_DIRECT | INPUT_MT_DROP_UNUSED);
	if (ret)
		return ret;

	ret = input_register_device(ts->input);
	if (ret)
		return ret;

	if (client->irq <= 0)
		return dev_err_probe(&client->dev, -EINVAL, "missing IRQ in DT\n");

	ret = devm_request_threaded_irq(&client->dev, client->irq, NULL,
					c4_ts_irq,
					IRQF_TRIGGER_FALLING | IRQF_ONESHOT,
					"cst3xx_ts", ts);
	if (ret)
		return dev_err_probe(&client->dev, ret,
				     "request_threaded_irq(%d) failed\n", client->irq);

	dev_info(&client->dev,
		 "CST3xx touchscreen ready (addr=0x%02x irq=%d %dx%d)\n",
		 client->addr, client->irq, ts->prop.max_x + 1, ts->prop.max_y + 1);
	return 0;
}

static const struct i2c_device_id c4_ts_id[] = {
	{ "cst3xx_ts", 0 },
	{ }
};
MODULE_DEVICE_TABLE(i2c, c4_ts_id);

static const struct of_device_id c4_ts_of_match[] = {
	{ .compatible = "hynitron,cst3xx" },
	{ .compatible = "hynitron,cst340" },
	{ }
};
MODULE_DEVICE_TABLE(of, c4_ts_of_match);

static struct i2c_driver c4_ts_driver = {
	.driver = {
		.name = "cst3xx_ts",
		.of_match_table = c4_ts_of_match,
		.probe_type = PROBE_PREFER_ASYNCHRONOUS,
	},
	.probe = c4_ts_probe,
	.id_table = c4_ts_id,
};
module_i2c_driver(c4_ts_driver);

MODULE_AUTHOR("KeenPlus C4 port");
MODULE_DESCRIPTION("Hynitron CST3xx touchscreen for the KeenPlus C4");
MODULE_LICENSE("GPL");
