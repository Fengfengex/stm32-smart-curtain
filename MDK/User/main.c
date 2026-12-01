#include "stm32f10x.h"
#include "Delay.h"
#include "OLED.h"
#include "AD.h"
#include "Servo.h"
#include "Key.h"
#include "CurtainAlert.h"
#include "CurtainLink.h"
#include <stdio.h>
#include <string.h>

#define ANGLE_OPEN              180
#define ANGLE_CLOSE             0
#define ADC_MAX_VALUE           4095U
#define DEFAULT_LIGHT_PERCENT   38U
#define CONFIRM_ROUNDS          30U
#define RAIN_WET_THRESHOLD      2800U
#define RAIN_DRY_THRESHOLD      3400U
#define RAIN_DRY_REFERENCE      4092U
#define RAIN_WET_REFERENCE      1600U

typedef enum
{
    MODE_AUTO,
    MODE_MANUAL,
    MODE_SET
} CurtainMode;

static CurtainMode mode = MODE_AUTO;
static uint8_t lightThreshold = DEFAULT_LIGHT_PERCENT;
static uint8_t isOpen = 0;
static uint8_t brightCount = 0;
static uint8_t darkCount = 0;
/* 上电时保持关闭，首次读到干态后允许开帘。 */
static uint8_t rainActive = 1;
static uint8_t rainBaselineReady;

/* Relative plate wetness between this board's measured dry and wet references. */
static uint8_t RainPercent(uint16_t raw)
{
    const uint16_t span = RAIN_DRY_REFERENCE - RAIN_WET_REFERENCE;
    if (raw >= RAIN_DRY_REFERENCE)
        return 0;
    if (raw <= RAIN_WET_REFERENCE)
        return 100;
    return (uint8_t)(((RAIN_DRY_REFERENCE - raw) * 100UL + span / 2U) / span);
}

/* TIM3 counts at 2 kHz. The icon illustrates commanded travel, not measured position. */
#define UI_TRAVEL_TICKS      1600U
#define UI_EDIT_TICKS        800U  /* 400 ms, the threshold briefly inverts after editing. */
#define UI_REJECT_TICKS      1600U
#define SCAN_SLOT_TICKS      10U
#define UI_CURTAIN_WIDTH     14U

static uint16_t motionStart;
static uint8_t initialOpening;
static uint8_t moving;
static uint8_t rainLabelInverted;
static uint16_t rainRejectStart;
static uint8_t thresholdInverted;
static uint16_t thresholdEditStart, latestLight, latestRain;

static uint8_t EstimatedOpening(void)
{
    uint8_t target = isOpen ? UI_CURTAIN_WIDTH : 0U;
    uint16_t elapsed;
    if (!moving)
        return target;
    elapsed = (uint16_t)(TIM_GetCounter(TIM3) - motionStart);
    if (elapsed >= UI_TRAVEL_TICKS)
    {
        moving = 0;
        return target;
    }
    return (uint8_t)(initialOpening + ((int32_t)target - initialOpening) * elapsed / (int32_t)UI_TRAVEL_TICKS);
}

static void DrawCurtainIcon(void)
{
    uint8_t opened = EstimatedOpening();
    uint8_t top[8], bottom[8], tile, i, x;
    for (tile = 0; tile < 2U; ++tile)
    {
        for (i = 0; i < 8U; ++i)
        {
            uint16_t column = 0x4002U; /* Window sill and rail. */
            x = tile * 8U + i;
            if (x == 0U || x == 15U)
                column = 0x7FFEU;
            else if (x > opened)
                column |= ((x - opened) % 3U == 0U) ? 0x300CU : 0x3FFCU;
            top[i] = (uint8_t)column;
            bottom[i] = (uint8_t)(column >> 8);
        }
        OLED_BufferTile(4, tile, top);
        OLED_BufferTile(5, tile, bottom);
    }
}

static void BufferWord(uint8_t row, uint8_t column, OLED_Symbol first, OLED_Symbol second)
{
    OLED_BufferSymbol(row, column, first);
    OLED_BufferSymbol(row, column + 2U, second);
}

static void DrawRainLabel(void)
{
    OLED_BufferStyledSymbol(1, 3, OLED_SYMBOL_RAIN, rainLabelInverted);
    OLED_BufferStyledSymbol(1, 5, rainActive ? OLED_SYMBOL_LOCK : OLED_SYMBOL_DROPLET, rainLabelInverted);
}

static void PollRainFeedback(void)
{
    if (rainLabelInverted && (uint16_t)(TIM_GetCounter(TIM3) - rainRejectStart) >= UI_REJECT_TICKS)
    {
        rainLabelInverted = 0;
        DrawRainLabel();
    }
}

static void BufferPercent(uint8_t row, uint8_t percent, uint8_t inverse)
{
    char field[5];
    snprintf(field, sizeof(field), "%3u%%", (unsigned)percent);
    OLED_BufferStyledText(row, 13, field, inverse);
}

static void DrawThreshold(void)
{
    BufferPercent(2, lightThreshold, thresholdInverted);
}

static void DrawMode(void)
{
    if (mode == MODE_SET)
    {
        BufferWord(2, 1, OLED_SYMBOL_LIGHT, OLED_SYMBOL_SHINE);
        BufferWord(2, 5, OLED_SYMBOL_SET, OLED_SYMBOL_PLACE);
        OLED_BufferText(2, 9, "    ");
        DrawThreshold();

        OLED_BufferText(3, 1, " >");
        BufferWord(3, 3, OLED_SYMBOL_OPEN, OLED_SYMBOL_CURTAIN);
        OLED_BufferText(3, 7, "   < ");
        BufferWord(3, 12, OLED_SYMBOL_CLOSE, OLED_SYMBOL_CURTAIN);
        OLED_BufferText(3, 16, " ");

        OLED_BufferText(4, 1, " ");
        OLED_BufferSymbol(4, 2, OLED_SYMBOL_OPEN);
        OLED_BufferText(4, 4, "+ ");
        OLED_BufferSymbol(4, 6, OLED_SYMBOL_CLOSE);
        OLED_BufferText(4, 8, "- ");
        BufferWord(4, 10, OLED_SYMBOL_MODE, OLED_SYMBOL_FORM);
        OLED_BufferSymbol(4, 14, OLED_SYMBOL_EXIT);
        OLED_BufferText(4, 16, " ");
    }
    else
    {
        OLED_BufferSymbol(4, 1, OLED_SYMBOL_GEAR);
        OLED_BufferText(4, 3, " ");
        BufferWord(4, 4, OLED_SYMBOL_MODE, OLED_SYMBOL_FORM);
        OLED_BufferText(4, 8, "     ");
        BufferWord(4, 13, mode == MODE_AUTO ? OLED_SYMBOL_AUTO : OLED_SYMBOL_HAND, OLED_SYMBOL_MOVE);
    }
}

static uint8_t LightPercent(uint16_t light)
{
    return (uint8_t)((ADC_MAX_VALUE - light) * 100UL / ADC_MAX_VALUE);
}

static void BufferReading(uint8_t row, uint16_t raw, uint8_t percent)
{
    char field[5];
    OLED_BufferText(row, 7, " ");
    snprintf(field, sizeof(field), "%4u", (unsigned)raw);
    OLED_BufferText(row, 8, field);
    OLED_BufferText(row, 12, " ");
    BufferPercent(row, percent, 0);
}

static void DrawReadings(uint16_t light, uint16_t rain)
{
    latestLight = light;
    latestRain = rain;
    if (mode == MODE_SET)
    {
        BufferWord(1, 1, rainActive ? OLED_SYMBOL_RAIN : OLED_SYMBOL_CURRENT,
                         rainActive ? OLED_SYMBOL_LOCK : OLED_SYMBOL_PRESENT);
        OLED_BufferText(1, 5, " ");
        BufferWord(1, 6, OLED_SYMBOL_LIGHT, OLED_SYMBOL_SHINE);
        OLED_BufferText(1, 10, "   ");
        BufferPercent(1, LightPercent(light), 0);
        return;
    }
    OLED_BufferSymbol(1, 1, rainActive ? OLED_SYMBOL_DROP_WET : OLED_SYMBOL_DROP_DRY);
    DrawRainLabel();
    BufferReading(1, rain, RainPercent(rain));

    OLED_BufferSymbol(2, 1, OLED_SYMBOL_SUN);
    BufferWord(2, 3, OLED_SYMBOL_LIGHT, OLED_SYMBOL_SHINE);
    BufferReading(2, light, LightPercent(light));
    DrawCurtainIcon();
}

static void DrawTarget(void)
{
    if (mode == MODE_SET)
        return;
    OLED_BufferText(3, 3, " ");
    BufferWord(3, 4, OLED_SYMBOL_WINDOW, OLED_SYMBOL_CURTAIN);
    OLED_BufferText(3, 8, "    ");
    OLED_BufferText(3, 12, isOpen ? " OPEN" : "CLOSE");
}

static void PollThresholdFeedback(void)
{
    if (thresholdInverted && (uint16_t)(TIM_GetCounter(TIM3) - thresholdEditStart) >= UI_EDIT_TICKS)
    {
        thresholdInverted = 0;
        DrawThreshold();
    }
}

static void SetMode(CurtainMode next)
{
    if (mode == next)
        return;
    brightCount = 0;
    darkCount = 0;
    mode = next;
    rainLabelInverted = 0;
    thresholdInverted = 0;
    CurtainLink_QueueEvent(next == MODE_AUTO ? LINK_MODE_AUTO :
                          next == MODE_MANUAL ? LINK_MODE_MANUAL : LINK_MODE_SET);
    DrawMode();
    DrawReadings(latestLight, latestRain);
    DrawTarget();
}

static void ChangeMode(void)
{
    SetMode(mode == MODE_SET ? MODE_AUTO : (CurtainMode)(mode + 1));
}

/* 上电时单独归位；运行中只在目标状态改变时更新舵机。 */
static void SetCurtain(uint8_t open, CurtainEvent cause)
{
    if (open == isOpen || (open && rainActive))
        return;

    initialOpening = EstimatedOpening();
    motionStart = TIM_GetCounter(TIM3);
    moving = 1;
    isOpen = open;
    Servo_SetAngle(open ? ANGLE_OPEN : ANGLE_CLOSE);
    CurtainAlert_OnMove(open);
    /* Log a new servo target, never an inferred physical arrival. */
    CurtainLink_QueueEvent(cause);
    DrawTarget();
}

static void UpdateRain(uint16_t rain)
{
    if (rain <= RAIN_WET_THRESHOLD || rain >= RAIN_DRY_THRESHOLD)
    {
        uint8_t wet = (rain <= RAIN_WET_THRESHOLD);
        /* A dry first sample establishes a baseline, not a rain-ended event. */
        if (rainBaselineReady ? wet != rainActive : wet)
            CurtainLink_QueueEvent(wet ? LINK_RAIN_ON : LINK_RAIN_OFF);
        rainBaselineReady = 1;
        rainActive = wet;
        if (!wet)
            rainLabelInverted = 0;
    }
    /* The boot-time rain lock also applies inside the hysteresis band. */
    CurtainAlert_SetRain(rainActive);

    if (rainActive)
    {
        brightCount = 0;
        darkCount = 0;
        SetCurtain(0, LINK_RAIN_CLOSE);
    }
}

static void SetLightThreshold(uint8_t percent)
{
    if (percent == lightThreshold)
        return;
    lightThreshold = percent;
    brightCount = 0;
    darkCount = 0;
    if (mode == MODE_SET)
    {
        thresholdEditStart = TIM_GetCounter(TIM3);
        thresholdInverted = 1;
        DrawThreshold();
    }
}

static void HandleKeys(uint8_t keys)
{
    if (keys & KEY_MODE)
    {
        ChangeMode();
        return;
    }

    if (mode == MODE_MANUAL)
    {
        if (keys == KEY_OPEN)
        {
            if (rainActive)
            {
                rainRejectStart = TIM_GetCounter(TIM3);
                rainLabelInverted = 1;
                DrawRainLabel();
                CurtainLink_QueueEvent(LINK_KEY_BLOCKED);
            }
            else
                SetCurtain(1, LINK_KEY_OPEN);
        }
        else if (keys == KEY_CLOSE)
            SetCurtain(0, LINK_KEY_CLOSE);
    }
    else if (mode == MODE_SET)
    {
        if (keys == KEY_OPEN && lightThreshold < 100U)
            SetLightThreshold(lightThreshold + 1U);
        else if (keys == KEY_CLOSE && lightThreshold > 0U)
            SetLightThreshold(lightThreshold - 1U);
    }
}

static void UpdateAutomatic(uint16_t light)
{
    const uint8_t percent = LightPercent(light);

    if (percent == lightThreshold)
    {
        brightCount = 0;
        darkCount = 0;
        return;
    }
    if (percent > lightThreshold)
    {
        darkCount = 0;
        if (brightCount < CONFIRM_ROUNDS)
            brightCount++;
        if (brightCount == CONFIRM_ROUNDS)
            SetCurtain(1, LINK_AUTO_OPEN);
    }
    else
    {
        brightCount = 0;
        if (darkCount < CONFIRM_ROUNDS)
            darkCount++;
        if (darkCount == CONFIRM_ROUNDS)
            SetCurtain(0, LINK_AUTO_CLOSE);
    }
}

static void ReportState(const char *reply, uint16_t light, uint16_t rain)
{
    static const char *const names[] = { "AUTO", "MANUAL", "SET" };
    char block[LINK_REPORT_BYTES];
    snprintf(block, sizeof(block),
             "%sSTATE mode=%s curtain=%s light=%u rain=%u wet=%u light_adc=%u light_threshold=%u light_edit=1\n",
             reply, names[mode], isOpen ? "OPEN" : "CLOSED",
             (unsigned)LightPercent(light), (unsigned)rain, (unsigned)rainActive,
             (unsigned)light, (unsigned)lightThreshold);
    CurtainLink_Send(block);
}

/* Accept only the canonical decimal representation of 0 through 100. */
static uint8_t SetThresholdFromCommand(const char *digits)
{
    unsigned value = 0;
    if (!*digits || (*digits == '0' && digits[1] != '\0'))
        return 0;
    while (*digits)
    {
        if (*digits < '0' || *digits > '9')
            return 0;
        value = 10U * value + (unsigned)(*digits++ - '0');
        if (value > 100U)
            return 0;
    }
    SetLightThreshold((uint8_t)value);
    return 1;
}

static const char *ApplyCommand(const char *line)
{
    static const char setLight[] = "SET LIGHT ";
    if (strncmp(line, setLight, sizeof(setLight) - 1U) == 0)
    {
        if (!SetThresholdFromCommand(line + sizeof(setLight) - 1U))
            return "ERR COMMAND\n";
    }
    else if (strcmp(line, "MODE AUTO") == 0)
        SetMode(MODE_AUTO);
    else if (strcmp(line, "MODE MANUAL") == 0)
        SetMode(MODE_MANUAL);
    else if (strcmp(line, "OPEN") == 0)
    {
        if (rainActive)
        {
            CurtainLink_QueueEvent(LINK_REMOTE_BLOCKED);
            return "ERR RAIN_LOCK\n";
        }
        if (mode != MODE_MANUAL)
            return "ERR MODE\n";
        SetCurtain(1, LINK_REMOTE_OPEN);
    }
    else if (strcmp(line, "CLOSE") == 0)
    {
        if (mode != MODE_MANUAL)
            return "ERR MODE\n";
        SetCurtain(0, LINK_REMOTE_CLOSE);
    }
    else if (strcmp(line, "STATUS") == 0)
        return "";
    else
        return "ERR COMMAND\n";
    return "OK\n";
}

static void PollLink(uint16_t light, uint16_t rain)
{
    char line[LINK_LINE_BYTES];
    if (CurtainLink_CanReport() && CurtainLink_Read(line))
        ReportState(ApplyCommand(line), light, rain);
}

int main(void)
{
    uint16_t light, rain;
    uint8_t reportRounds = 0;
    uint16_t slotStart, spent;
    uint8_t i;
    uint32_t sum;

    CurtainLink_Init();
    CurtainAlert_Init();
    OLED_Init();
    AD_Init();
    Servo_Init();
    Key_Init();
    Servo_SetAngle(ANGLE_CLOSE);

    DrawTarget();
    DrawMode();

    while (1)
    {
        sum = 0;
        for (i = 0; i < 8; i++)
        {
            sum += AD_GetValue();
            Delay_ms(2);
        }
        light = sum / 8;
        rain = AD_GetRainValue();
        UpdateRain(rain);
        if (mode == MODE_AUTO && !rainActive)
            UpdateAutomatic(light);
        DrawReadings(light, rain);

        if (!reportRounds && CurtainLink_CanReport())
        {
            ReportState("", light, rain);
            reportRounds = 4;
        }
        if (reportRounds)
            reportRounds--;

        /* 将原来的一次 100 ms 等待拆开；按键多次扫描，光照只累计一轮。 */
        for (i = 0; i < 20; i++)
        {
            slotStart = TIM_GetCounter(TIM3);
            HandleKeys(Key_Scan());
            PollLink(light, rain);
            CurtainAlert_Poll();
            CurtainLink_PollEvents();
            PollRainFeedback();
            PollThresholdFeedback();
            OLED_FlushStep();
            spent = (uint16_t)(TIM_GetCounter(TIM3) - slotStart);
            if (spent < SCAN_SLOT_TICKS)
                Delay_us((SCAN_SLOT_TICKS - spent) * 500U);
        }
    }
}
