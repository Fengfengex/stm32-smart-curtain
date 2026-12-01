#ifndef __OLED_H
#define __OLED_H

#include <stdint.h>

typedef enum
{
    OLED_SYMBOL_DROP_DRY,
    OLED_SYMBOL_DROP_WET,
    OLED_SYMBOL_SUN,
    OLED_SYMBOL_GEAR,
    OLED_SYMBOL_RAIN,
    OLED_SYMBOL_DROPLET,
    OLED_SYMBOL_LOCK,
    OLED_SYMBOL_LIGHT,
    OLED_SYMBOL_SHINE,
    OLED_SYMBOL_WINDOW,
    OLED_SYMBOL_CURTAIN,
    OLED_SYMBOL_MODE,
    OLED_SYMBOL_FORM,
    OLED_SYMBOL_AUTO,
    OLED_SYMBOL_MOVE,
    OLED_SYMBOL_HAND,
    OLED_SYMBOL_SET,
    OLED_SYMBOL_PLACE,
    OLED_SYMBOL_OPEN,
    OLED_SYMBOL_CLOSE,
    OLED_SYMBOL_CURRENT,
    OLED_SYMBOL_PRESENT,
    OLED_SYMBOL_BRIGHT,
    OLED_SYMBOL_WHEN,
    OLED_SYMBOL_DARK,
    OLED_SYMBOL_EXIT,
    OLED_SYMBOL_COUNT
} OLED_Symbol;

void OLED_Init(void);
/* Buffered text uses one-based row/column. Tile addressing uses zero-based page/column. */
void OLED_BufferText(uint8_t line, uint8_t column, const char *text);
void OLED_BufferStyledText(uint8_t line, uint8_t column, const char *text, uint8_t inverse);
void OLED_BufferTile(uint8_t page, uint8_t tile, const uint8_t pixels[8]);
/* One 16x16 pictogram or CJK character occupies two adjacent text columns. */
void OLED_BufferSymbol(uint8_t line, uint8_t column, OLED_Symbol symbol);
void OLED_BufferStyledSymbol(uint8_t line, uint8_t column, OLED_Symbol symbol, uint8_t inverse);
void OLED_FlushStep(void);
void OLED_Clear(void);
void OLED_ShowChar(uint8_t Line, uint8_t Column, char Char);
void OLED_ShowString(uint8_t Line, uint8_t Column, char *String);
void OLED_ShowNum(uint8_t Line, uint8_t Column, uint32_t Number, uint8_t Length);
void OLED_ShowSignedNum(uint8_t Line, uint8_t Column, int32_t Number, uint8_t Length);
void OLED_ShowHexNum(uint8_t Line, uint8_t Column, uint32_t Number, uint8_t Length);
void OLED_ShowBinNum(uint8_t Line, uint8_t Column, uint32_t Number, uint8_t Length);
void OLED_WriteCommand(uint8_t Command);
#endif
