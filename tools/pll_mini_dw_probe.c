#include <assert.h>

#include "pll_mini.h"

static unsigned int written[2];
static unsigned int read_mask[2];
static unsigned int write_mask[2];

static unsigned int bank_for(unsigned long addr)
{
    assert((addr > REG_FIRST_LOCK_ADDR && addr <= REG_FIRST_ENP_ADDR)
           || (addr > REG_SECOND_LOCK_ADDR && addr <= REG_SECOND_ENP_ADDR));
    return addr >= REG_SECOND_LOCK_ADDR;
}

static unsigned int bit_for(unsigned long addr, unsigned int bank)
{
    unsigned long offset = addr - (bank ? REG_SECOND_LOCK_ADDR : REG_FIRST_LOCK_ADDR);

    assert(offset % 4 == 0);
    return 1U << (offset / 4);
}

void cpu_config_read(unsigned int *value, unsigned long addr)
{
    unsigned int bank = bank_for(addr);
    unsigned int bit = bit_for(addr, bank);

    assert(!(read_mask[bank] & bit));
    read_mask[bank] |= bit;
    *value = 0x80000000U;
}

void cpu_config_write(unsigned long addr, unsigned int data)
{
    unsigned int bank = bank_for(addr);
    unsigned int bit = bit_for(addr, bank);
    unsigned int expected = 0;

    assert(!(write_mask[bank] & bit));
    assert(read_mask[bank] & bit);
    write_mask[bank] |= bit;
    switch (addr) {
    case REG_FIRST_FBDIV_ADDR: expected = 6; break;
    case REG_FIRST_P_ADDR: expected = 2; break;
    case REG_FIRST_R_ADDR: expected = 1; break;
    case REG_SECOND_FBDIV_ADDR: expected = 4; break;
    case REG_SECOND_P_ADDR: expected = 1; break;
    case REG_SECOND_R_ADDR: expected = 0; break;
    case REG_FIRST_ENP_ADDR: case REG_SECOND_ENP_ADDR:
    case REG_FIRST_ENR_ADDR: case REG_SECOND_ENR_ADDR:
    case REG_FIRST_PWRON_ADDR: case REG_SECOND_PWRON_ADDR:
        expected = 1;
        break;
    }
    assert(data == (0x80000000U | expected));
    written[bank]++;
}

int main(void)
{
    assert(pll_mini_config() == 0);
    assert(written[0] == 12 && written[1] == 12);
    assert(read_mask[0] == write_mask[0] && read_mask[1] == write_mask[1]);
    return 0;
}
