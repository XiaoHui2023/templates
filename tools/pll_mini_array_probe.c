#include <assert.h>

#include "pll_mini.h"

static unsigned int seen;

void cpu_config_read(unsigned int *value, unsigned long address)
{
    (void)value;
    (void)address;
    assert(!"ordinary configuration must not read registers");
}

void cpu_config_write(unsigned long address, unsigned int data)
{
    unsigned int bit = 0;
    switch (address) {
    case REG_STARTUP_ETH_ADDR:
        assert(data == 0x710);
        bit = 1;
        break;
    case REG_STARTUP_SELECTOR_ADDR:
        assert(data == 8);
        bit = 2;
        break;
    case REG_STARTUP_ROUTE_ADDR:
        assert(data == 0x680);
        bit = 4;
        break;
    default:
        assert(!"unexpected register address");
    }
    assert(!(seen & bit));
    seen |= bit;
}

int main(void)
{
    assert(pll_mini_config() == 0);
    assert(seen == 7);
    return 0;
}
