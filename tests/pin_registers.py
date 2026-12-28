"""Cross-check the pin/RMT fixture against unmodified ESP-IDF v5.5.7 headers."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

from supervised_pins import A, B, INPUTS, M8, M9, OFF, OUTPUTS, P, R, RESET, check, controller, fields

HEADERS = ("rmt_reg", "gpio_reg", "reg_base", "io_mux_reg", "pcr_reg", "pmu_reg", "lp_aon_reg")
CONTRACT = "89e6cd77d4e4f90389d97817d8fc53ac83a5083dff70870842f7dd54e58cfa12"


def sdk_files(components):
    root = Path("soc/esp32c6")
    paths = [root / "register/soc" / (h + ".h") for h in HEADERS]
    paths += [root / "include/soc" / (h + ".h") for h in ("gpio_sig_map", "pmu_icg_mapping", "soc_caps")]
    data = {p: (components / p).read_bytes() for p in sorted(paths)}
    listing = "".join(f"{sha256(blob).hexdigest()}  {p.as_posix()}\n" for p, blob in data.items())
    check(sha256(listing.encode()).hexdigest() == CONTRACT, "unrecognized C6 header set")
    return {p.stem: blob.decode() for p, blob in data.items()}


def bits(header):
    """SDK reset fields, excluding write triggers and volatile address pointers."""
    control = {}
    for line in header.splitlines():
        if reg := re.match(r"#define (\w+_REG) \(DR_REG_\w+_BASE \+ 0x[0-9a-f]+\)", line):
            key = reg[1]
            control[key] = {}
        if m := re.match(r"/\*\* (\w+) : (\S+); bitpos: \[(\d+)(?::(\d+))?\]; default: (\d+);", line):
            if m[2] == "WT" or "ADDR" in m[1]:
                continue
            high, low, word = int(m[3]), int(m[4] or m[3]), int(m[5])
            for i in range(low, high + 1):
                check(i not in control[key], f"overlapping {key} bit {i}")
                control[key][i] = (word >> (i - low)) & 1
    return control


def verify(components):
    sdk = sdk_files(components)
    constants = {k: int(v, 0) for text in sdk.values() for k, v in
                 re.findall(r"(?m)^#define\s+(\w+)[ \t]+(0[xX][0-9a-fA-F]+|\d+)[uUlL]*\b", text)}
    constants["REG_IO_MUX_BASE"] = constants["DR_REG_IO_MUX_BASE"]
    reg = {k: constants[base] + int(v, 16) for text in sdk.values() for k, base, v in
           re.findall(r"(?m)^#define (\w+)\s+\(((?:DR_)?REG_\w+_BASE) \+ (0x[\da-f]+)\)", text)
           if base in constants}
    gpio = ["PMU_CLK_STATE2", "PMU_CLK_STATE1", "PCR_IOMUX_CONF", "PCR_IOMUX_CLK_CONF",
            "GPIO_CLOCK_GATE", "LP_AON_GPIO_HOLD0", "PMU_POWER_HP_PAD",
            "PMU_HP_ACTIVE_HP_SYS_CNTL", "PMU_HP_MODEM_HP_SYS_CNTL", "PMU_HP_SLEEP_HP_SYS_CNTL",
            "PERIPHS_IO_MUX_GPIO8_U", "PERIPHS_IO_MUX_GPIO9_U", "GPIO_PIN8", "GPIO_PIN9",
            "GPIO_STATUS", "GPIO_OUT", "GPIO_ENABLE"]
    for name, (addr, _, _) in zip(gpio, fields(), strict=True):
        check(reg[name if name.endswith("_U") else name + "_REG"] == addr, name)
    check((M8, M9, A, B) == (reg["PERIPHS_IO_MUX_GPIO8_U"], reg["PERIPHS_IO_MUX_GPIO9_U"],
                             reg["GPIO_FUNC8_OUT_SEL_CFG_REG"], reg["GPIO_FUNC9_OUT_SEL_CFG_REG"]),
          "target pads")
    check(constants["SOC_GPIO_PIN_COUNT"] == len(OUTPUTS) + 2 == 31, "C6 pad count")
    check(sorted(int(m[1]) for k in reg if (m := re.fullmatch(r"GPIO_FUNC(\d+)_IN_SEL_CFG_REG", k)))
          == INPUTS, "sparse input range changed")
    for direction, base, indices in (("IN", 0x154, INPUTS), ("OUT", 0x554, range(31))):
        for i in indices:
            key = f"GPIO_FUNC{i}_{direction}_SEL_CFG_REG"
            check(reg[key] == P + base + 4 * i, key)
    check([constants[f"RMT_SIG_OUT{i}_IDX"] for i in (0, 1)] == [71, 72], "channel routes")
    check([constants[f"RMT_SIG_IN{i}_IDX"] for i in (0, 1)] == [71, 72], "receive routes")
    check(constants["SIG_GPIO_OUT_IDX"] == RESET and OFF == RESET | 512, "software OE")
    for profile, bank in zip(fields()[:2], ("APB", "FUNC"), strict=True):
        check(profile[2] == [constants[f"PMU_ICG_{bank}_ENA_{block}"] for block in ("RMT", "IOMUX")],
              "PMU gates")
    group = ["PCR_RMT_CONF", "PCR_RMT_SCLK_CONF", "RMT_SYS_CONF", "RMT_TX_SIM",
             "RMT_INT_ENA", "RMT_INT_RAW", "RMT_CH0CONF0", "RMT_CH1CONF0", "RMT_CH2CONF0",
             "RMT_CH2CONF1", "RMT_CH3CONF0", "RMT_CH3CONF1",
             *(f"RMT_CH{i}STATUS" for i in range(4)), "RMT_CH0_TX_LIM", "RMT_CH1_TX_LIM",
             "RMT_CH2_RX_LIM", "RMT_CH3_RX_LIM"]
    control = bits(sdk["rmt_reg"])
    control.update(bits(sdk["pcr_reg"]))
    for name, (addr, expected, significant) in zip(group, controller(), strict=True):
        k = name + "_REG"
        check(reg[k] == addr, k)
        raw = control[k]
        check(sorted(raw) == list(significant), f"{k} mask {set(raw) ^ set(significant)}")
        value = sum(bit << i for i, bit in raw.items())
        check(value == expected, f"{k}: SDK {value:#x} fixture {expected:#x}")
    check(constants["DR_REG_RMT_BASE"] == R, "RMT base")
    print(f"Pinned IDF C6 headers: {len(gpio)} pads/gates, {len(group)} RMT profiles, "
          f"{len(INPUTS)} input addresses, 31 outputs; declarations only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("components", type=Path)
    verify(parser.parse_args().components)
