#include <assert.h>

#include "pll_mini.h"

static unsigned int dw_fbdiv, dw_p, dw_r;
static unsigned int sc_div;
static unsigned int inno_fbdiv, inno_refdiv, inno_p1, inno_p2, inno_r1, inno_r2;
static unsigned int tci_clkf, tci_bwadj, divider;
static unsigned int seen;

void cpu_config_read(unsigned int *data, unsigned long addr)
{
    (void)addr;
    *data = 0;
}

void cpu_config_write(unsigned long addr, unsigned int data)
{
    switch (addr) {
    case REG_BLK_PLL_DW_FBDIV_ADDR: dw_fbdiv = (data >> 2) & 127; break;
    case REG_BLK_PLL_DW_P_ADDR: dw_p = data & 7; break;
    case REG_BLK_PLL_DW_R_ADDR: dw_r = data & 7; break;
    case REG_BLK_PLL_SC_DIV_ADDR: sc_div = data; break;
    case REG_BLK_PLL_INNO_FBDIV_ADDR: inno_fbdiv = data & 15; break;
    case REG_BLK_PLL_INNO_REFDIV_ADDR: inno_refdiv = data & 1; break;
    case REG_BLK_PLL_INNO_POSTDIV1_0_ADDR: inno_p1 = data & 7; break;
    case REG_BLK_PLL_INNO_POSTDIV2_0_ADDR: inno_p2 = data & 1; break;
    case REG_BLK_PLL_INNO_POSTDIV1_1_ADDR: inno_r1 = data & 7; break;
    case REG_BLK_PLL_INNO_POSTDIV2_1_ADDR: inno_r2 = data & 1; break;
    case REG_BLK_PLL_TCI_CLKF_ADDR: tci_clkf = data & 3; break;
    case REG_BLK_PLL_TCI_BWADJ_ADDR: tci_bwadj = data & 3; break;
    case REG_BLK_DIV0_CTRL_ADDR: divider = ((data >> 8) & 255) + 1; break;
    default: return;
    }
    seen++;
}

int main(void)
{
    const unsigned int ref_hz = 24000000;
    unsigned int actual;

    assert(pll_mini_config() == 0);
    assert(seen >= 13);
    actual = ref_hz * dw_fbdiv / (dw_p + 1);
    assert(actual == 1296000000 && dw_r == 4);
    assert(divider == 2 && actual / divider == 648000000);
    assert(ref_hz * ((sc_div >> 16) & 31)
           / ((sc_div & 63) * ((sc_div >> 12) & 7) * ((sc_div >> 8) & 7)) == 200000000);
    assert(inno_refdiv == 1);
    assert(ref_hz * inno_fbdiv / (inno_refdiv * (inno_p1 + 1) * (inno_p2 + 1)) == 72000000);
    assert(ref_hz * inno_fbdiv / (inno_refdiv * (inno_r1 + 1) * (inno_r2 + 1)) == 48000000);
    assert(ref_hz * tci_clkf == 72000000 && tci_bwadj == tci_clkf);
    return 0;
}
