#include "Key.h"
#include "stm32f10x.h"

#define KEY_COUNT           3U
#define KEY_STABLE_SAMPLES  3U

static uint8_t stablePressed;
static uint8_t changedSamples[KEY_COUNT];

void Key_Init(void)
{
    GPIO_InitTypeDef gpio;
    uint8_t i;

    RCC_APB2PeriphClockCmd(RCC_APB2Periph_GPIOA | RCC_APB2Periph_GPIOB, ENABLE);
    GPIO_StructInit(&gpio);
    gpio.GPIO_Mode = GPIO_Mode_IPU;
    gpio.GPIO_Pin = GPIO_Pin_11 | GPIO_Pin_1;
    GPIO_Init(GPIOB, &gpio);
    gpio.GPIO_Pin = GPIO_Pin_6;
    GPIO_Init(GPIOA, &gpio);

    stablePressed = 0;
    for (i = 0; i < KEY_COUNT; i++)
    {
        changedSamples[i] = 0;
    }
}

uint8_t Key_Scan(void)
{
    uint8_t rawPressed = 0;
    uint8_t newPresses = 0;
    uint8_t i;
    uint8_t bit;

    if (GPIO_ReadInputDataBit(GPIOB, GPIO_Pin_11) == Bit_RESET)
    {
        rawPressed |= KEY_OPEN;
    }
    if (GPIO_ReadInputDataBit(GPIOB, GPIO_Pin_1) == Bit_RESET)
    {
        rawPressed |= KEY_CLOSE;
    }
    if (GPIO_ReadInputDataBit(GPIOA, GPIO_Pin_6) == Bit_RESET)
    {
        rawPressed |= KEY_MODE;
    }

    for (i = 0; i < KEY_COUNT; i++)
    {
        bit = (uint8_t)(1U << i);
        if ((rawPressed & bit) == (stablePressed & bit))
        {
            changedSamples[i] = 0;
            continue;
        }

        changedSamples[i]++;
        if (changedSamples[i] == KEY_STABLE_SAMPLES)
        {
            /* Both press and release must stay stable for three samples. */
            stablePressed ^= bit;
            changedSamples[i] = 0;
            newPresses |= rawPressed & bit;
        }
    }
    return newPresses;
}
