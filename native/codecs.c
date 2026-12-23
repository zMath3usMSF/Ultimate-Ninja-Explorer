/* Fast versions of the compressions of the PSP games. une/codecs.py works without this library, only slower.
   Build: native/build.bat */
#include <math.h>
#include <string.h>
#include <stdlib.h>
#define API __declspec(dllexport)
typedef unsigned char u8;
typedef unsigned int u32;

/* ---- LZSS of Ultimate Ninja Heroes 1 and 2 (4096 byte window that starts at 0xFEE, zero filled) */

API int lzss_unpack(const u8 *in, int n, u8 *out, int size)
{
    int i = 0, o = 0;
    while (i < n && o < size) {
        int flags = in[i++];
        for (int bit = 0; bit < 8 && o < size; bit++, flags >>= 1) {
            if (flags & 1) {
                if (i >= n) return o;
                out[o++] = in[i++];
            } else {
                if (i + 1 >= n) return o;
                int at = in[i] | (in[i + 1] & 0xF0) << 4, count = (in[i + 1] & 15) + 3;
                int back = (o + 0xFEE - at) & 0xFFF;
                i += 2;
                if (!back) back = 4096;
                for (; count-- && o < size; o++)
                    out[o] = o - back >= 0 ? out[o - back] : 0;
            }
        }
    }
    return o;
}

#define HASH(p) ((((p)[0] << 10) ^ ((p)[1] << 5) ^ (p)[2]) & 0x7FFF)

/* Hash chains shared by both encoders. */
static int longest(const u8 *in, int n, int p, const int *head, const int *prev, int window, int limit,
                   int closest, int tries, int *back)
{
    int best = 0;
    if (p + 3 > n) return 0;
    if (limit > n - p) limit = n - p;
    for (int q = head[HASH(in + p)]; q >= 0 && p - q <= window && tries--; q = prev[q]) {
        int k = 0;
        if (p - q < closest) continue;
        if (best && in[q + best] != in[p + best]) continue;
        while (k < limit && in[q + k] == in[p + k]) k++;
        if (k > best) {
            best = k;
            *back = p - q;
            if (k == limit) break;
        }
    }
    return best;
}

/* out needs n + n / 8 + 16 bytes. */
API int lzss_pack(const u8 *in, int n, u8 *out)
{
    int *head = malloc(0x8000 * sizeof(int)), *prev = malloc((n + 1) * sizeof(int));
    int p = 0, o = 0;
    if (!head || !prev) { free(head); free(prev); return -1; }
    memset(head, 255, 0x8000 * sizeof(int));
#define INSERT(k) if ((k) + 2 < n) { int h = HASH(in + (k)); prev[k] = head[h]; head[h] = (k); }
    while (p < n) {
        int at = o++, flags = 0;
        for (int bit = 0; bit < 8 && p < n; bit++) {
            int back = 0, next = 0, len = longest(in, n, p, head, prev, 4095, 18, 1, 256, &back);
            if (len >= 3 && len < 18) {      /* one step of lazy matching */
                int b2 = 0;
                INSERT(p)
                next = longest(in, n, p + 1, head, prev, 4095, 18, 1, 256, &b2);
                if (next > len) len = 0;
            } else INSERT(p)
            if (len >= 3) {
                int pos = (p - back + 0xFEE) & 0xFFF;
                out[o++] = pos;
                out[o++] = (pos >> 4 & 0xF0) | (len - 3);
                for (int k = 1; k < len; k++) INSERT(p + k)
                p += len;
            } else {
                flags |= 1 << bit;
                out[o++] = in[p++];
            }
        }
        out[at] = flags;
    }
    free(head);
    free(prev);
    return o;
}

/* ---- CRILAYLA of the .CPK files. The body is read backwards, both the bits and the output. */

typedef struct { const u8 *p; int at; u32 pool; int left; } Bits;

static u32 take(Bits *b, int n)
{
    u32 v = 0;
    while (n > 0) {
        if (!b->left) {
            b->pool = b->at >= 0 ? b->p[b->at--] : 0;
            b->left = 8;
        }
        int k = n < b->left ? n : b->left;
        v = v << k | (b->pool >> (b->left - k) & ((1 << k) - 1));
        b->left -= k;
        n -= k;
    }
    return v;
}

/* in: the packed body (after the 16 byte header), n bytes. Writes size bytes. */
API int layla_unpack(const u8 *in, int n, u8 *out, int size)
{
    static const int steps[4] = {2, 3, 5, 8};
    Bits b = {in, n - 1, 0, 0};
    int o = size - 1;
    while (o >= 0) {
        if (take(&b, 1)) {
            int back = take(&b, 13) + 3, len = 3, level, v;
            for (level = 0; level < 4; level++) {
                v = take(&b, steps[level]);
                len += v;
                if (v != (1 << steps[level]) - 1) break;
            }
            if (level == 4)
                do { v = take(&b, 8); len += v; } while (v == 255);
            if (o + back >= size) return -1;
            for (; len-- && o >= 0; o--) out[o] = out[o + back];
        } else out[o--] = take(&b, 8);
    }
    return size;
}

typedef struct { u8 *p; int at; int fill; } Put;

static void give(Put *b, u32 v, int n)
{
    while (n--) {
        if (!b->fill) { b->p[b->at] = 0; b->fill = 8; }
        b->fill--;
        b->p[b->at] |= (v >> n & 1) << b->fill;
        if (!b->fill) b->at++;
    }
}

/* Packs the n bytes in reading order "from the end"; out needs n + n / 7 + 64 bytes. */
API int layla_pack(const u8 *source, int n, u8 *out)
{
    static const int steps[4] = {2, 3, 5, 8};
    u8 *in = malloc(n + 1);
    int *head = malloc(0x8000 * sizeof(int)), *prev = malloc((n + 1) * sizeof(int)), p = 0;
    Put b = {out, 0, 0};
    if (!in || !head || !prev) { free(in); free(head); free(prev); return -1; }
    for (int i = 0; i < n; i++) in[i] = source[n - 1 - i];
    memset(head, 255, 0x8000 * sizeof(int));
    while (p < n) {
        int back = 0, len = longest(in, n, p, head, prev, 8194, 1 << 20, 3, 128, &back);
        INSERT(p)
        if (len >= 3) {
            int rest = len - 3, level, k;
            give(&b, 1, 1);
            give(&b, back - 3, 13);
            for (level = 0; level < 4; level++) {
                int top = (1 << steps[level]) - 1, v = rest < top ? rest : top;
                give(&b, v, steps[level]);
                rest -= v;
                if (v != top) break;
            }
            if (level == 4)
                for (;;) {
                    int v = rest < 255 ? rest : 255;
                    give(&b, v, 8);
                    rest -= v;
                    if (v != 255) break;
                }
            for (k = 1; k < len; k++) INSERT(p + k)
            p += len;
        } else {
            give(&b, 0, 1);
            give(&b, in[p++], 8);
        }
    }
    if (b.fill) b.at++;
    while (b.at & 3) out[b.at++] = 0;
    for (int i = 0, j = b.at - 1; i < j; i++, j--) { u8 t = out[i]; out[i] = out[j]; out[j] = t; }
    free(in);
    free(head);
    free(prev);
    return b.at;
}

/* ADX (CRI): 4 bits per sample, 18 bytes for 32 samples of a channel. Returns the samples of each channel. */
API int adx_decode(const u8 *in, int size, short *out, int samples, int channels, int c1, int c2) {
    int p = 0, at = 0;
    int s1[8] = {0}, s2[8] = {0};
    if (channels < 1 || channels > 8) return -1;
    for (; at < samples && p + 18 * channels <= size; at += 32)
        for (int c = 0; c < channels; c++, p += 18) {
            int scale = (in[p] << 8 | in[p + 1]) + 1;
            if (in[p] & 0x80) return at;
            for (int i = 0; i < 32; i++) {
                int v = in[p + 2 + i / 2];
                v = i & 1 ? v & 15 : v >> 4;
                if (v & 8) v -= 16;
                v = v * scale + ((c1 * s1[c] + c2 * s2[c]) >> 12);
                v = v < -32768 ? -32768 : v > 32767 ? 32767 : v;
                s2[c] = s1[c];
                s1[c] = v;
                if (at + i < samples) out[(at + i) * channels + c] = (short)v;
            }
        }
    return at < samples ? at : samples;
}

/* AHX (CRI): MPEG-2 audio layer II, mono, where each frame ends right after its data. See codecs.py */
typedef struct { const u8 *p; int at, end; } Msb;

static int msb(Msb *b, int n) {
    int v = 0;
    while (n--) {
        v = v << 1 | (b->at < b->end ? b->p[b->at >> 3] >> (7 - (b->at & 7)) & 1 : 0);
        b->at++;
    }
    return v;
}

API int ahx_decode(const u8 *in, int size, short *out, int samples, const double *window) {
    static const int fine[16] = {0, 3, 5, 7, 9, 15, 31, 63, 127, 255, 511, 1023, 2047, 4095, 8191, 16383};
    static const int middle[8] = {0, 3, 5, 9, 15, 31, 63, 127};
    double turn[64][32], v[16][64] = {{0}};
    int at = 0, p = 0, now = 0;
    for (int i = 0; i < 64; i++)
        for (int k = 0; k < 32; k++) turn[i][k] = cos((16 + i) * (2 * k + 1) * 3.14159265358979323846 / 64);
    while (p + 4 <= size && at < samples) {
        if (in[p] != 0xFF || (in[p + 1] & 0xFE) != 0xF4) { p++; continue; }
        Msb b = {in + p + 4, 0, (size - p - 4) * 8};
        int levels[30], share[30], scale[30][3];
        double band[36][32] = {{0}};
        for (int k = 0; k < 30; k++) levels[k] = k < 4 ? fine[msb(&b, 4)] : middle[msb(&b, k < 11 ? 3 : 2)];
        for (int k = 0; k < 30; k++) if (levels[k]) share[k] = msb(&b, 2);
        for (int k = 0; k < 30; k++) if (levels[k]) {
            int *s = scale[k];
            s[0] = s[1] = s[2] = msb(&b, 6);
            if (share[k] == 0) { s[1] = msb(&b, 6); s[2] = msb(&b, 6); }
            if (share[k] == 1) s[2] = msb(&b, 6);
            if (share[k] == 3) s[1] = s[2] = msb(&b, 6);
        }
        for (int part = 0; part < 12; part++)
            for (int k = 0; k < 30; k++) {
                int n = levels[k], s[3], width = 0;
                if (!n) continue;
                if (n == 3 || n == 5 || n == 9) {
                    int x = msb(&b, n == 3 ? 5 : n == 5 ? 7 : 10);
                    s[0] = x % n; s[1] = x / n % n; s[2] = x / n / n % n;
                } else {
                    while (n >> width) width++;
                    for (int j = 0; j < 3; j++) s[j] = msb(&b, width);
                }
                double f = pow(2, 1 - scale[k][part / 4] / 3.0) / n;
                for (int j = 0; j < 3; j++) band[3 * part + j][k] = (2 * s[j] + 1 - n) * f;
            }
        if (b.at > b.end) break;
        for (int t = 0; t < 36; t++) {
            now = (now + 15) & 15;
            for (int i = 0; i < 64; i++) {
                double x = 0;
                for (int k = 0; k < 30; k++) x += turn[i][k] * band[t][k];
                v[now][i] = x;
            }
            for (int j = 0; j < 32 && at < samples; j++, at++) {
                double x = 0;
                for (int i = 0; i < 8; i++)
                    x += v[(now + 2 * i) & 15][j] * window[64 * i + j] + v[(now + 2 * i + 1) & 15][32 + j] * window[64 * i + 32 + j];
                x = floor(x * 32768 + 0.5);
                out[at] = (short)(x < -32768 ? -32768 : x > 32767 ? 32767 : x);
            }
        }
        p += 4 + (b.at + 7) / 8;
    }
    return at;
}

/* ADX from samples; `samples` is a multiple of 32. Tries a few scales for each block and keeps the best one. */
API void adx_encode(const short *in, int samples, int channels, u8 *out, int c1, int c2) {
    int s1[8] = {0}, s2[8] = {0};
    for (int at = 0; at < samples; at += 32)
        for (int c = 0; c < channels; c++, out += 18) {
            int a = s1[c], b = s2[c], low = 0, high = 0, end1 = 0, end2 = 0, base;
            double best = 1e300;
            for (int i = 0; i < 32; i++) {
                int x = in[(at + i) * channels + c], d = x - ((c1 * a + c2 * b) >> 12);
                if (d < low) low = d;
                if (d > high) high = d;
                b = a; a = x;
            }
            base = (high + 6) / 7;
            if ((7 - low) / 8 > base) base = (7 - low) / 8;
            for (int step = -4; step <= 4; step++) {
                int scale = base + base * step / 16;
                u8 block[18] = {0};
                double error = 0;
                scale = scale < 1 ? 1 : scale > 0x1000 ? 0x1000 : scale;
                a = s1[c]; b = s2[c];
                block[0] = (scale - 1) >> 8; block[1] = (scale - 1) & 255;
                for (int i = 0; i < 32; i++) {
                    int x = in[(at + i) * channels + c], guess = (c1 * a + c2 * b) >> 12;
                    int q = (int)floor((double)(x - guess) / scale + 0.5), v;
                    q = q < -8 ? -8 : q > 7 ? 7 : q;
                    v = q * scale + guess;
                    v = v < -32768 ? -32768 : v > 32767 ? 32767 : v;
                    error += (double)(v - x) * (v - x);
                    b = a; a = v;
                    block[2 + i / 2] |= (q & 15) << (i & 1 ? 0 : 4);
                }
                if (error < best) { best = error; end1 = a; end2 = b; memcpy(out, block, 18); }
            }
            s1[c] = end1; s2[c] = end2;
        }
}

/* PlayStation ADPCM: blocks of 16 bytes with 28 samples */
static const int VAG[5][2] = {{0, 0}, {60, 0}, {115, -52}, {98, -55}, {122, -60}};

API int adpcm_decode(const u8 *in, int blocks, short *out) {
    int a = 0, b = 0, n = 0;
    for (int k = 0; k < blocks; k++, in += 16) {
        if (in[1] == 7) break;
        int f = in[0] >> 4, shift = in[0] & 15;
        if (f > 4) f = 4;
        for (int i = 0; i < 28; i++) {
            int q = in[2 + i / 2] >> (i & 1 ? 4 : 0) & 15;
            int x = (((q ^ 8) - 8) * 4096 >> shift) + ((a * VAG[f][0] + b * VAG[f][1] + 32) >> 6);
            x = x < -32768 ? -32768 : x > 32767 ? 32767 : x;
            b = a; a = x;
            out[n++] = (short)x;
        }
    }
    return n;
}

API void adpcm_encode(const short *in, int blocks, u8 *out) {
    int a = 0, b = 0;
    for (int k = 0; k < blocks; k++, in += 28, out += 16) {
        double best = 1e300;
        int a1 = 0, b1 = 0;
        for (int f = 0; f < 5; f++)
            for (int shift = 0; shift <= 12; shift++) {
                double error = 0;
                int y = a, z = b, step = 4096 >> shift;
                u8 block[16] = {0};
                block[0] = (u8)(f << 4 | shift);
                for (int i = 0; i < 28 && error < best; i++) {
                    int guess = (y * VAG[f][0] + z * VAG[f][1] + 32) >> 6, x;
                    int q = (int)floor((double)(in[i] - guess) / step + 0.5);
                    q = q < -8 ? -8 : q > 7 ? 7 : q;
                    x = q * step + guess;
                    x = x < -32768 ? -32768 : x > 32767 ? 32767 : x;
                    error += (double)(x - in[i]) * (x - in[i]);
                    z = y; y = x;
                    block[2 + i / 2] |= (q & 15) << (i & 1 ? 4 : 0);
                }
                if (error < best) { best = error; a1 = y; b1 = z; memcpy(out, block, 16); }
            }
        a = a1; b = b1;
    }
}
