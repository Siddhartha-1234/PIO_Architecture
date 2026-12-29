// usb_pc.h: bit coding for the ESP32 when it plays the PC on a low-speed USB bus (dev usbh, card 25).
// Plain C, so it is checked on a computer too (lab/check_usb_pc.py). The pin timing is in pio_bridge.ino.
#include <stdint.h>
#include <stdbool.h>

enum { U_OUT = 0xE1, U_IN = 0x69, U_SETUP = 0x2D, U_DATA0 = 0xC3, U_DATA1 = 0x4B, U_ACK = 0xD2, U_NAK = 0x5A, U_STALL = 0x1E };
enum { LV_SE0 = 0, LV_K = 1, LV_J = 2 };             // bit 0 = D+, bit 1 = D-

typedef struct { uint8_t lv[140]; int n; } UsbLevels;  // one level per bit time, with SYNC, stuffing and end of packet

static void up_bits(UsbLevels *L, int *ones, uint32_t v, int n) {
  for (int i = 0; i < n; i++) {
    int b = v >> i & 1, last = L->n ? L->lv[L->n - 1] : LV_J;
    L->lv[L->n++] = (uint8_t)(b ? last : last ^ 3);
    *ones = b ? *ones + 1 : 0;
    if (*ones == 6) { L->lv[L->n] = L->lv[L->n - 1] ^ 3; L->n++; *ones = 0; }
  }
}
static uint32_t up_crc(uint32_t v, int n, uint32_t poly, uint32_t c, uint32_t inv) {   // reflected
  for (int i = 0; i < n; i++) c = ((c ^ (v >> i)) & 1) ? c >> 1 ^ poly : c >> 1;
  return c ^ inv;
}
static void up_end(UsbLevels *L) { L->lv[L->n++] = LV_SE0; L->lv[L->n++] = LV_SE0; L->lv[L->n++] = LV_J; }

static void up_token(UsbLevels *L, uint8_t pid, uint8_t addr, uint8_t ep) {
  int ones = 0; uint32_t v = addr | ep << 7;
  L->n = 0;
  up_bits(L, &ones, 0x80, 8); up_bits(L, &ones, pid, 8);
  up_bits(L, &ones, v, 11); up_bits(L, &ones, up_crc(v, 11, 0x14, 0x1F, 0x1F), 5);
  up_end(L);
}
static void up_data(UsbLevels *L, uint8_t pid, const uint8_t *d, int n) {
  int ones = 0; uint32_t c = 0xFFFF;
  L->n = 0;
  up_bits(L, &ones, 0x80, 8); up_bits(L, &ones, pid, 8);
  for (int i = 0; i < n; i++) { up_bits(L, &ones, d[i], 8); c = up_crc(d[i], 8, 0xA001, c, 0); }
  up_bits(L, &ones, c ^ 0xFFFF, 16);
  up_end(L);
}
static void up_hand(UsbLevels *L, uint8_t pid) {
  int ones = 0; L->n = 0;
  up_bits(L, &ones, 0x80, 8); up_bits(L, &ones, pid, 8); up_end(L);
}

// Decode a captured packet. t[i] (cycles) and lv[i]: the time and the new level of every change; the first entry is
// the first K, the last one the J after the end of packet. Returns the number of data bytes, or a negative error:
// -1 not a packet, -2 missing stuff bit, -3 wrong SYNC or PID, -4 wrong CRC, -5 too long.
static int up_decode(const uint32_t *t, const uint8_t *lv, int n, uint32_t bit, uint8_t *pid, uint8_t *out, int max) {
  uint8_t b[16] = {0}; int nb = 0, ones = 0;
  if (n < 4 || lv[0] != LV_K) return -1;
  int i = 0;
  for (;;) {
    if (i + 1 >= n) return -1;                       // no end of packet
    // Both wires low for at least a bit: the end. Shorter: only the moment between two levels (seen on the board)
    if (lv[i] == LV_SE0 && t[i + 1] - t[i] > bit) break;
    int k = (int)((t[i + 1] - t[i] + bit / 2) / bit);
    if (lv[i] != LV_K && lv[i] != LV_J) {            // both high, or a late second wire: part of the next level
      i++; continue;
    }
    for (int j = 0; j < k; j++) {                    // the first bit after a change is a 0, the others are 1s
      int v = j > 0;
      if (ones == 6) { if (v) return -2; ones = 0; continue; }
      ones = v ? ones + 1 : 0;
      if (nb >= 8 * (int)sizeof(b)) return -5;
      if (v) b[nb / 8] |= (uint8_t)(1 << nb % 8);
      nb++;
    }
    i++;
  }
  if (nb % 8 || nb < 16 || b[0] != 0x80 || ((b[1] ^ b[1] >> 4) & 15) != 15) return -3;
  *pid = b[1];
  int len = nb / 8 - 2;
  if ((b[1] & 3) != 3) return len ? -3 : 0;          // a handshake has no data
  if (len < 2) return -3;
  uint32_t c = 0xFFFF;
  for (int j = 0; j < len - 2; j++) c = up_crc(b[2 + j], 8, 0xA001, c, 0);
  if ((c ^ 0xFFFF) != (uint32_t)(b[len] | b[len + 1] << 8)) return -4;
  if (len - 2 > max) return -5;
  for (int j = 0; j < len - 2; j++) out[j] = b[2 + j];
  return len - 2;
}
