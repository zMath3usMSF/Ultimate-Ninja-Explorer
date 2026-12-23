/* ATRAC3+ encoder: 16 bit sound -> blocks that the PSP (and FFmpeg) can play.
 *
 * The format is the one that the decoder of FFmpeg describes (Maxim Poliakovski, LGPL 2.1 or later), and its tables come from there.
 * This file is under the same licence.
 *
 * Every frame has 2048 samples and a fixed number of bytes: 16 bands (PQF), an MDCT of 256 samples with a sine window in each one,
 * and 32 units of the spectrum with their own step. What is used of the format: gain control before the attacks, spectrum of the second
 * channel copied from the first one, and noise in the units that got no bits. The tones (GHA) are not used. */
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "atrac3p_tables.h"

#define API __declspec(dllexport)
#define PI 3.14159265358979323846
#define NOISE_LEVEL 6     /* power compensation: noise of 1.0 * step / 2 in the units with one bit */
#define NOISE_RMS 0.286f  /* of the noise table of the decoder */

typedef struct { uint8_t len[256]; uint16_t code[256]; } Codes;
static const uint16_t POS[33] = {0, 16, 32, 48, 64, 80, 96, 112, 128, 160, 192, 224, 256, 288, 320, 352, 384, 448, 512, 576, 640, 704, 768, 896,
                                 1024, 1152, 1280, 1408, 1536, 1664, 1792, 1920, 2048};
static const int MAX[8] = {0, 1, 2, 3, 5, 7, 15, 31};
static Codes wl_codes[4], ct_codes[4], sf_codes[8], spectra[112], gain_codes[11];
static float filter[16][384], analysis[16][384], cosines[128][256], window[256];
static float quiet[32], spread[32][32], bark[32];
static volatile long ready;

/* ------------------------------------------------------------ tables */

static const uint8_t *build(const uint8_t *cb, const uint8_t *symbols, Codes *c) {
    uint32_t code = 0;
    memset(c, 0, sizeof *c);
    for (int b = 1; b <= 12; b++)
        for (int i = cb[b - 1]; i > 0; i--) {
            c->len[*symbols] = b;
            c->code[*symbols++] = (uint16_t)(code >> (32 - b));
            code += 1u << (32 - b);
        }
    return symbols;
}

API int at3p_init(void) {
    const uint8_t *x = wl_ct_xlats;
    if (ready) return 0;
    for (int i = 0; i < 4; i++) x = build(ct_cbs[i], build(wl_cbs[i], x, &wl_codes[i]), &ct_codes[i]);
    if (x != wl_ct_xlats + sizeof wl_ct_xlats) return 1;
    x = sf_xlats;
    for (int i = 0; i < 8; i++) x = build(sf_cbs[i], x, &sf_codes[i]);
    if (x != sf_xlats + sizeof sf_xlats) return 2;
    x = spectra_xlats;
    for (int i = 0; i < 112; i++)
        if (spectra_cbs[i][0] >= 0) x = build((const uint8_t *)spectra_cbs[i], x, &spectra[i]);
        else spectra[i] = spectra[-spectra_cbs[i][0]];
    if (x > spectra_xlats + sizeof spectra_xlats) return 3;  /* the last ones are of no table */
    x = gain_xlats;
    for (int i = 0; i < 11; i++) x = build(gain_cbs[i], x, &gain_codes[i]);
    if (x != gain_xlats + sizeof gain_xlats) return 4;

    /* what one sample of each band becomes in the decoder. The analysis is the same filter */
    for (int k = 0; k < 16; k++) {
        double d[16], power = 0;
        for (int n = 0; n < 16; n++) d[n] = cos(PI / 64 * (2 * n + 1 - 32) * (2 * k + 1)) / 1024;
        for (int t = 0; t < 12; t++)
            for (int i = 0; i < 8; i++) {
                /* even rows of the history use the first half of the coefficients, odd ones the second */
                filter[k][t * 32 + i] = (float)(d[8 + i] * ipqf_coeffs1[t][i]);
                filter[k][t * 32 + 8 + i] = (float)(d[15 - i] * ipqf_coeffs1[t][i + 8]);
                filter[k][t * 32 + 16 + i] = (float)(d[7 - i] * ipqf_coeffs2[t][i]);
                filter[k][t * 32 + 24 + i] = (float)(d[i] * ipqf_coeffs2[t][i + 8]);
            }
        for (int n = 0; n < 384; n++) power += (double)filter[k][n] * filter[k][n];
        for (int n = 0; n < 384; n++) analysis[k][n] = (float)(filter[k][n] / power);
        if (k == 8)
            quiet[0] = (float)(1 / power / 64 / 32768 / 32768);  /* power of a line for noise of 1 unit of 16 bit */
    }
    for (int k = 0; k < 128; k++)
        for (int n = 0; n < 256; n++) cosines[k][n] = (float)(cos(PI / 512 * (2 * n + 1 + 128) * (2 * k + 1)) / 64);
    for (int n = 0; n < 256; n++) window[n] = (float)sin((n + .5) * PI / 256);

    float unit = quiet[0];
    for (int q = 0; q < 32; q++) {
        double f = (POS[q] + POS[q + 1]) / 2. * 22.05 / 2048;
        double a = 3.64 * pow(f, -.8) - 6.5 * exp(-.6 * (f - 3.3) * (f - 3.3)) + .001 * f * f * f * f;
        quiet[q] = unit * (float)pow(10, ((a < -5 ? -5 : a > 30 ? 30 : a) - 12) / 10);
        bark[q] = (float)(13 * atan(.76 * f) + 3.5 * atan(f * f / 56.25));
    }
    for (int q = 0; q < 32; q++)
        for (int j = 0; j < 32; j++) {
            double d = bark[q] - bark[j];
            spread[q][j] = (float)pow(10, -(d > 0 ? 10 * d : -25 * d) / 10);
        }
    ready = 1;
    return 0;
}

/* ------------------------------------------------------------ bits */

typedef struct { uint8_t *b; int n; } Bits;  /* without b it only counts */

static void put(Bits *w, uint32_t v, int n) {
    if (w->b)
        for (int i = n - 1, p = w->n; i >= 0; i--, p++)
            if (v >> i & 1) w->b[p >> 3] |= 128 >> (p & 7);
    w->n += n;
}
#define BAD 100000
static void put_code(Bits *w, const Codes *c, int v) {
    v &= 255;
    if (!c->len[v]) w->n += BAD;
    else put(w, c->code[v], c->len[v]);
}

/* ------------------------------------------------------------ analysis */

typedef struct { int n, level[7], place[7]; } Gain;

static void bands(const float *x, float out[16][128]) {
    for (int k = 0; k < 16; k++)
        for (int s = 0; s < 128; s++) {
            const float *p = x + s * 16, *h = analysis[k];
            float v = 0;
            for (int i = 0; i < 384; i++) v += p[i] * h[i];
            out[k][s] = v;
        }
}

/* Gain that the decoder applies to a block: small before an attack, so the noise of the frame does not come before it. */
static void find_gain(const float *a, const float *b, float floor, int points, Gain *g) {
    float top = 0, all, seen;
    int step[32], last;
    g->n = 0;
    for (int i = 0; i < 128; i++) if (fabsf(a[i]) > top) top = fabsf(a[i]);
    seen = top > floor ? top : floor;
    all = seen;
    for (int i = 0; i < 128; i++) if (fabsf(b[i]) > all) all = fabsf(b[i]);
    for (int s = 0; s < 32; s++) {
        for (int i = 0; i < 4; i++) if (fabsf(b[s * 4 + i]) > seen) seen = fabsf(b[s * 4 + i]);
        step[s] = (int)floorf(log2f(all / seen) + .01f);
        if (step[s] > 6) step[s] = 6;
    }
    if (step[0] < 2) return;
    last = step[0];
    for (int s = 1; s < 32 && g->n < points; s++)
        if (step[s] < last && (step[s] <= last - 2 || !step[s] || g->n + 1 < points)) {
            if (g->n + 1 == points && step[s]) continue;  /* the last point goes to the normal level */
            g->level[g->n] = 6 + last;
            g->place[g->n++] = s - 1;
            last = step[s];
        }
}

static void curve(const Gain *g, float *out) {
    int p = 0;
    for (int i = 0; i < g->n; i++) {
        float v = exp2f((float)(6 - g->level[i])), to = i + 1 < g->n ? (float)g->level[i + 1] : 6.f, inc = exp2f((g->level[i] - to) / 4);
        for (; p < g->place[i] * 4; p++) out[p] = v;
        for (int j = 0; j < 4 && p < 128; j++, p++, v *= inc) out[p] = v;
    }
    for (; p < 128; p++) out[p] = 1;
}

static void transform(const float *a, const float *b, const Gain *before, const Gain *now, int band, float *out) {
    float x[256], g[128], start = now->n ? exp2f((float)(6 - now->level[0])) : 1.f;
    curve(before, g);
    for (int i = 0; i < 128; i++) x[i] = a[i] / (g[i] * start) * window[i];
    curve(now, g);
    for (int i = 0; i < 128; i++) x[128 + i] = b[i] / g[i] * window[128 + i];
    for (int k = 0; k < 128; k++) {
        const float *c = cosines[k];
        float v = 0;
        for (int i = 0; i < 256; i++) v += x[i] * c[i];
        out[band & 1 ? 127 - k : k] = v;
    }
}

/* ------------------------------------------------------------ frame */

typedef struct {
    float x[2][2048];             /* spectrum in the order of the coded channels */
    float power[2][32], peak[2][32], mask[2][32];
    Gain gain[2][16];             /* of the real channels */
    uint8_t swap[16], negate[16];
    int channels, units, bands;
} Frame;

typedef struct {
    int wl[2][32], sf[2][32], ct[2][32], copy[2][32];
    int16_t q[2][2048];
    int used, full, type[2];
} Choice;

static void measure(Frame *f, int c) {
    float e[32], tone[32];
    for (int u = 0; u < f->units; u++) {
        double s = 0, l = 0;
        float top = 0;
        int n = POS[u + 1] - POS[u];
        for (int i = POS[u]; i < POS[u + 1]; i++) {
            float v = f->x[c][i] * f->x[c][i];
            s += v;
            l += logf(v + 1e-9f);
            if (v > top) top = v;
        }
        f->power[c][u] = e[u] = (float)(s / n);
        f->peak[c][u] = sqrtf(top);
        tone[u] = (float)((log(s / n + 1e-9) - l / n) * 4.343);  /* 2.5 dB for noise */
        /* the numbers of this formula and of code() were chosen by measuring the noise over the masking at 64 kbit/s */
        tone[u] = tone[u] < 4 ? 0 : tone[u] > 20 ? 1 : (tone[u] - 4) / 16;
    }
    for (int u = 0; u < f->units; u++) {
        float s = 0;
        for (int j = 0; j < f->units; j++) s += spread[u][j] * e[j];
        s *= powf(10, -(tone[u] * (15 - bark[u] * .3f) + (1 - tone[u]) * 6) / 10);
        f->mask[c][u] = s > quiet[u] ? s : quiet[u];
    }
}

static int spectrum_bits(const int16_t *q, int n, int table, Bits *w) {
    const uint8_t *t = spectra_tabs[table];
    const Codes *c = &spectra[table];
    int group = t[0], size = t[1], bits = t[2], sign = t[3], mask = (1 << bits) - 1, total = 0;
    for (int p = 0; p < n; p += group * size) {
        if (group > 1) {
            int any = 0;
            for (int i = 0; i < group * size; i++) any |= q[p + i];
            total++;
            if (w) put(w, any != 0, 1);
            if (!any) continue;
        }
        for (int j = 0; j < group; j++) {
            const int16_t *v = q + p + j * size;
            int s = 0, extra = 0;
            for (int i = 0; i < size; i++) {
                s |= ((sign ? v[i] : abs(v[i])) & mask) << (i * bits);
                if (!sign && v[i]) extra++;
            }
            if (!c->len[s]) return BAD;
            total += c->len[s] + extra;
            if (w) {
                put(w, c->code[s], c->len[s]);
                if (!sign) for (int i = 0; i < size; i++) if (v[i]) put(w, v[i] < 0, 1);
            }
        }
    }
    return total;
}

/* Each "put_x" tries all the ways that it knows to write a list, or writes it in the way it is told. */

static void put_lengths(Bits *w, const Choice *h, int c, int units, int way) {
    const int *v = h->wl[c], *r = h->wl[0];
    int mode = way & 3, table = way >> 2 & 3, fill = way >> 4 & 3, n = units;
    if (fill) {
        while (n > 1 && v[n - 1] == (fill == 2)) n--;
        if (fill == 2 && c) for (n = units; n > 1 && v[n - 1] < 2; n--);
        if (n > 31) { w->n += BAD; return; }
    }
    put(w, mode, 2);
    if (mode == 0) {
        if (way >> 2) w->n += BAD;
        for (int i = 0; i < units; i++) put(w, v[i], 3);
        return;
    }
    if (mode == 3) put(w, 0, 2);
    else if (!c) { w->n += BAD; return; }
    put(w, fill, 2);
    if (fill) put(w, n, 5);
    put(w, table, 2);
    for (int i = 0; i < n; i++) {
        int d = mode == 1 ? v[i] - r[i] : mode == 2 ? i ? v[i] - v[i - 1] - r[i] + r[i - 1] : v[0] - r[0] : i ? v[i] - v[i - 1] : 0;
        if (mode == 3 && !i) put(w, v[0], 3);
        else put_code(w, &wl_codes[table], d & 7);
    }
    if (fill == 2 && c) for (int i = n; i < units; i++) put(w, v[i], 1);
}

static void put_scales(Bits *w, const Choice *h, int c, int way) {
    const int *v = h->sf[c], *r = h->sf[0];
    int mode = way & 3, table = way >> 2 & 3, shape = way >> 4, n = h->used;
    put(w, mode, 2);
    if (mode == 0) { for (int i = 0; i < n; i++) put(w, v[i], 6); return; }
    if (mode == 3 && c) { for (int i = 0; i < n; i++) if (v[i] != r[i]) w->n += BAD; return; }
    if (mode == 3) {
        put(w, 0, 2);
        put(w, table, 2);
        put(w, v[0], 6);
        for (int i = 1; i < n; i++) put_code(w, &sf_codes[table], (v[i] - v[i - 1]) & 63);
        return;
    }
    if (c) {
        put(w, table, 2);
        for (int i = 0; i < n; i++) put_code(w, &sf_codes[table], (mode == 1 || !i ? v[i] - r[i] : v[i] - v[i - 1] - r[i] + r[i - 1]) & 63);
        return;
    }
    if (mode == 1) { w->n += BAD; return; }
    int d[32], sum = 0, base;
    for (int i = 0; i < n; i++) {
        d[i] = v[i] + (i > 2 ? sf_shapes[shape][qu_to_seg[i] - 1] : 0);
        sum += d[i];
    }
    base = (sum + n / 2) / n;
    if (base < 0 || base > 63) { w->n += BAD; return; }
    put(w, table, 2);
    put(w, base, 6);
    put(w, shape, 6);
    for (int i = 0; i < n; i++) {
        int k = d[i] - base;
        if (k < -8 || k > 7) { w->n += BAD; return; }
        put_code(w, &sf_codes[table + 4], sf_codes[table + 4].len[k & 15] ? k & 15 : k & 255);
    }
}

static void put_tables(Bits *w, const Choice *h, int c, int way) {
    const int *v = h->ct[c], *r = h->ct[0];
    int mask = h->full ? 7 : 3, before = 0;
    const Codes *t = &ct_codes[h->full ? 1 : 0], *d = &ct_codes[h->full ? 2 : 0], *m = &ct_codes[h->full ? 3 : 0];
    put(w, h->type[c], 1);
    put(w, way, 2);
    if (way == 3 && !c) { w->n += BAD; return; }
    put(w, 0, 1);
    for (int i = 0; i < h->used; i++)
        if (h->wl[c][i]) {
            if (way == 0) put(w, v[i], 2 + h->full);
            else if (way == 1 || way == 2 && !i) put_code(w, t, v[i]);
            else if (way == 2) put_code(w, d, (v[i] - before) & mask);
            else put_code(w, m, (v[i] - r[i]) & mask);
            before = v[i];
        } else if (c && h->wl[0][i])
            put(w, v[i], 1);
}

/* the cheapest of the ways from..to */
#define BEST(result, ways, call) do { int least = 1 << 30; result = 0; \
    for (int way = 0; way < (ways); way++) { Bits t = {0, 0}; Bits *w = &t; call; if (t.n < least) { least = t.n; result = way; } } } while (0)

static void put_flags(Bits *w, const uint8_t *v, int n) {
    int s = 0;
    for (int i = 0; i < n; i++) s += v[i];
    put(w, s > 0, 1);
    if (!s) return;
    put(w, s < n, 1);
    if (s < n) for (int i = 0; i < n; i++) put(w, v[i], 1);
}

/* first: the gain of the first channel, when this is the second one */
static void put_gain(Bits *w, const Gain *g, const Gain *first, int n_bands) {
    int n = n_bands;
    while (n && !g[n - 1].n) n--;
    put(w, n > 0, 1);
    if (!n) return;
    put(w, n - 1, 4);
    put(w, 0, 1);
    Bits a = {0, 0};
    for (int i = 0; i < n; i++) put_code(&a, &gain_codes[0], g[i].n);
    put(w, a.n < n * 3, 2);
    for (int i = 0; i < n; i++) if (a.n < n * 3) put_code(w, &gain_codes[0], g[i].n); else put(w, g[i].n, 3);
    for (int part = 0; part < 2; part++) {
        Bits t[2] = {{0, 0}, {0, 0}};
        int best = 0;
        for (int go = 0; go < 3; go++) {
            int way = go < 2 ? go : best;
            Bits *o = go < 2 ? &t[go] : w;
            put(o, way && first ? 2 : way, 2);
            for (int i = 0; i < n; i++) {
                if (way && first && g[i].n) {  /* the second channel can say "like the first one" */
                    int same = g[i].n <= first[i].n;
                    for (int k = 0; same && k < g[i].n; k++) same = part ? g[i].place[k] == first[i].place[k] : g[i].level[k] == first[i].level[k];
                    if (!part || g[i].n <= first[i].n) put(o, !same, 1);
                    if (same) continue;
                }
                for (int k = 0; k < g[i].n; k++)
                    if (!part) {
                        if (!way) put(o, g[i].level[k], 4);
                        else put_code(o, &gain_codes[k ? 3 : 2], k ? (g[i].level[k] - g[i].level[k - 1]) & 15 : g[i].level[0]);
                    } else if (way && k) put_code(o, &gain_codes[g[i].level[k] <= g[i].level[k - 1] ? 7 : 9], g[i].place[k] - g[i].place[k - 1]);
                    else if (way || !k || g[i].place[k - 1] < 15) put(o, g[i].place[k], 5);
                    else if (g[i].place[k - 1] < 30) {
                        int b = 0;
                        while ((30 - g[i].place[k - 1]) >> b) b++;
                        put(o, g[i].place[k] - g[i].place[k - 1] - 1, b);
                    }
            }
            if (go == 1) best = t[1].n < t[0].n;
        }
    }
}

/* Steps, numbers and tables for a level of noise. Returns the bits, and writes them if there is where. */
static int code(const Frame *f, float noise, Choice *h, Bits *out) {
    Bits none = {0, 0}, *w = out ? out : &none;
    if (!out) {
        memset(h->wl, 0, sizeof h->wl);
        memset(h->copy, 0, sizeof h->copy);
        for (int c = 0; c < f->channels; c++)
            for (int u = 0; u < f->units; u++) {
                const float *x = f->x[c] + POS[u];
                int16_t *q = h->q[c] + POS[u];
                int n = POS[u + 1] - POS[u], wl = 0, sf = 0;
                float power = f->power[c][u], limit = f->mask[c][u] * noise * powf(power / f->mask[c][u] + 1, .15f);
                if (c && h->wl[0][u] > 0 && power > limit * .5f) {  /* the same numbers with another scale? */
                    const int16_t *m = h->q[0] + POS[u];
                    float a = 0, b = 0;
                    for (int i = 0; i < n; i++) { a += x[i] * m[i]; b += (float)m[i] * m[i]; }
                    if (b > 0 && a > 0) {
                        float s = a / b, e = 0;
                        sf = (int)lrintf(3 * log2f(s / mant_tab[h->wl[0][u]]) + 15.5f);
                        if (sf >= 0 && sf < 64) {
                            s = sf_tab[sf] * mant_tab[h->wl[0][u]];
                            for (int i = 0; i < n; i++) { float d = x[i] - s * m[i]; e += d * d; }
                            if (e / n < limit * 1.5f) {
                                h->copy[c][u] = 1;
                                h->sf[c][u] = sf;
                                memcpy(q, m, n * 2);
                                continue;
                            }
                        }
                    }
                }
                if (power > limit) {
                    float step = sqrtf(limit * 12), inverse;
                    for (wl = 1; wl < 8; wl++) {
                        sf = (int)floorf(3 * log2f(step / mant_tab[wl]) + 15.51f);
                        if (sf > 63) sf = 63;
                        if (sf >= 0 && f->peak[c][u] <= sf_tab[sf] * mant_tab[wl] * (MAX[wl] + .5f)) break;
                    }
                    if (wl == 8) {
                        wl = 7;
                        sf = (int)ceilf(3 * log2f(f->peak[c][u] / (31.5f * mant_tab[7])) + 15.5f);
                        sf = sf < 0 ? 0 : sf > 63 ? 63 : sf;
                    }
                    inverse = 1 / (sf_tab[sf] * mant_tab[wl]);
                    int any = 0;
                    for (int i = 0; i < n; i++) {
                        int v = (int)(fabsf(x[i]) * inverse + (wl < 3 ? .4f : .45f));
                        if (v > MAX[wl]) v = MAX[wl];
                        any |= v;
                        q[i] = (int16_t)(x[i] < 0 ? -v : v);
                    }
                    if (!any) wl = 0;
                }
                if (!wl) {
                    memset(q, 0, n * 2);
                    if (u > 1 && power > quiet[u] * 2) {  /* only noise */
                        sf = (int)lrintf(3 * log2f(sqrtf(power) * .5f / (mant_tab[1] / 2 * NOISE_RMS)) + 15.5f);
                        if (sf >= 0 && sf < 64) wl = 1;
                    }
                }
                h->wl[c][u] = wl;
                h->sf[c][u] = sf;
            }
        h->used = 0;
        for (int u = 0; u < f->units; u++) if (h->wl[0][u] || h->wl[1][u]) h->used = u + 1;
        for (int c = 0; c < f->channels; c++)  /* scales that nobody uses: the ones that cost less */
            for (int u = 0; u < h->used; u++)
                if (!h->wl[c][u] && !h->copy[c][u]) h->sf[c][u] = c ? h->sf[0][u] : u ? h->sf[0][u - 1] : 30;
        /* tables */
        int cost[2][2][32][8], least = 1 << 30;
        Choice *k = h;
        int save[2][32], type[2] = {0, 0}, full = 1;
        for (int c = 0; c < f->channels; c++)
            for (int u = 0; u < h->used; u++)
                if (h->wl[c][u])
                    for (int s = 0; s < 2; s++)
                        for (int t = 0; t < 8; t++)
                            cost[c][s][u][t] = spectrum_bits(h->q[c] + POS[u], POS[u + 1] - POS[u], (s * 8 + t) * 7 + h->wl[c][u] - 1, 0);
        for (k->full = 0; k->full < 2; k->full++) {
            int sum = 0;
            int mine[2][32], kind[2] = {0, 0};
            for (int c = 0; c < f->channels; c++) {
                int low = 1 << 30;
                for (int s = 0; s < 2; s++) {
                    int total = 0, way;
                    for (int u = 0; u < h->used; u++) {
                        int b = 1 << 30;
                        h->ct[c][u] = !h->wl[c][u] && !h->copy[c][u];
                        if (!h->wl[c][u]) continue;
                        for (int t = 0; t < (k->full ? 8 : 4); t++) {
                            int v = cost[c][s][u][k->full ? t : ct_restricted[s][h->wl[c][u] - 1][t]];
                            if (v < b) { b = v; h->ct[c][u] = t; }
                        }
                        total += b;
                    }
                    h->type[c] = s;
                    BEST(way, 4, put_tables(w, h, c, way));
                    Bits t = {0, 0};
                    put_tables(&t, h, c, way);
                    total += t.n;
                    if (total < low) { low = total; kind[c] = s; memcpy(mine[c], h->ct[c], sizeof mine[c]); }
                }
                sum += low;
                h->type[c] = kind[c];
                memcpy(h->ct[c], mine[c], sizeof mine[c]);
            }
            if (sum < least) { least = sum; full = k->full; memcpy(save, mine, sizeof save); memcpy(type, kind, sizeof type); }
        }
        h->full = full;
        memcpy(h->ct, save, sizeof save);
        memcpy(h->type, type, sizeof type);
    }
    int way, coded = h->used ? qu_to_subband[h->used - 1] + 1 : 0;
    put(w, 0, 1);
    put(w, f->channels - 1, 2);
    put(w, f->units - 1, 5);
    put(w, 0, 1);
    for (int c = 0; c < f->channels; c++) {
        BEST(way, 48, put_lengths(w, h, c, f->units, way));
        put_lengths(w, h, c, f->units, way);
    }
    if (h->used) {
        for (int c = 0; c < f->channels; c++) {
            BEST(way, 16, put_scales(w, h, c, way));
            if (!c) {
                Bits t = {0, 0};
                int other;
                put_scales(&t, h, 0, way);
                BEST(other, 256, put_scales(w, h, 0, 2 | way << 2));
                Bits t2 = {0, 0};
                put_scales(&t2, h, 0, 2 | other << 2);
                if (t2.n < t.n) way = 2 | other << 2;
            }
            put_scales(w, h, c, way);
        }
        put(w, h->full, 1);
        for (int c = 0; c < f->channels; c++) {
            BEST(way, 4, put_tables(w, h, c, way));
            put_tables(w, h, c, way);
        }
        for (int c = 0; c < f->channels; c++) {
            for (int u = 0; u < h->used; u++)
                if (h->wl[c][u]) {
                    int t = h->full ? h->ct[c][u] : ct_restricted[h->type[c]][h->wl[c][u] - 1][h->ct[c][u]];
                    int n = spectrum_bits(h->q[c] + POS[u], POS[u + 1] - POS[u], (h->type[c] * 8 + t) * 7 + h->wl[c][u] - 1, out);
                    if (!out) w->n += n;
                }
            if (h->used > 2) for (int i = 0; i < power_groups[coded - 1]; i++) put(w, NOISE_LEVEL, 4);
        }
    }
    if (f->channels == 2) {
        put_flags(w, f->swap, coded);
        put_flags(w, f->negate, coded);
    }
    put(w, 0, f->channels);  /* sine windows */
    for (int c = 0; c < f->channels; c++) put_gain(w, f->gain[c], c ? f->gain[0] : 0, f->bands);
    put(w, 0, 2);            /* no tones, no noise */
    put(w, 3, 2);            /* end */
    return w->n;
}

/* pcm: all the sound. Sample 0 is the sample "lead" of what the decoder gives. Writes the frames first..first+count-1.
 * units: how many of the 32 parts of the spectrum. Returns 0, or the number of the frame that does not fit + 1. */
API int64_t at3p_encode(const int16_t *pcm, int64_t samples, int channels, int block, int lead, int units, int64_t first, int64_t count, uint8_t *out) {
    float *x = malloc((2048 + 384) * sizeof *x), (*sub)[3][16][128] = calloc(2, sizeof *sub);
    Frame *f = calloc(1, sizeof *f);
    Choice *h = calloc(2, sizeof *h);
    Gain before[2][16];
    int64_t bad = 0;
    memset(before, 0, sizeof before);
    f->channels = channels;
    f->units = units;
    f->bands = qu_to_subband[units - 1] + 1;
    for (int64_t n = first - 2; n < first + count && !bad; n++) {
        /* bands of the block n + 1. A frame has the blocks n and n + 1 */
        for (int c = 0; c < channels; c++) {
            memmove(sub[c][0], sub[c][1], sizeof sub[c][0]);
            int64_t at = (n + 1) * 2048 - lead;
            for (int i = 0; i < 2048 + 384; i++) x[i] = at + i >= 0 && at + i < samples ? pcm[(at + i) * channels + c] / 32768.f : 0;
            bands(x, sub[c][1]);
        }
        if (n < first - 1) continue;
        float raw[2][2048];
        memset(f->x, 0, sizeof f->x);
        for (int c = 0; c < channels; c++)
            for (int b = 0; b < f->bands; b++) {
                find_gain(sub[c][0][b], sub[c][1][b], 8 * sqrtf(quiet[20] * 64), b < 4 ? 4 : 3, &f->gain[c][b]);
                if (n >= first) transform(sub[c][0][b], sub[c][1][b], &before[c][b], &f->gain[c][b], b, raw[c] + b * 128);
                before[c][b] = f->gain[c][b];
            }
        if (n < first) continue;
        for (int b = 0; b < f->bands; b++) {
            float l = 0, r = 0, both = 0;
            f->swap[b] = f->negate[b] = 0;
            if (channels == 2) {
                for (int i = b * 128; i < b * 128 + 128; i++) { l += raw[0][i] * raw[0][i]; r += raw[1][i] * raw[1][i]; both += raw[0][i] * raw[1][i]; }
                f->swap[b] = r > l * 1.5f;
                f->negate[b] = both < 0 && both * both > .25f * l * r;
            }
            for (int c = 0; c < channels; c++)
                for (int i = b * 128; i < b * 128 + 128; i++) {
                    float v = raw[c][i];
                    f->x[c ^ f->swap[b]][i] = c && f->negate[b] ? -v : v;
                }
        }
        for (int c = 0; c < channels; c++) measure(f, c);
        float low = -40, high = 60;
        int found = 0, size = block * 8;
        for (int i = 0; i < 11; i++) {
            float g = i ? (low + high) / 2 : 60;
            if (code(f, powf(10, g / 10), &h[0], 0) <= size) { high = g; found = 1; h[1] = h[0]; }
            else if (!i) break;
            else low = g;
        }
        uint8_t *to = out + (n - first) * block;
        memset(to, 0, block);
        if (found) { Bits w = {to, 0}; code(f, 0, &h[1], &w); }
        else bad = n + 1;
    }
    free(x); free(sub); free(f); free(h);
    return bad;
}
