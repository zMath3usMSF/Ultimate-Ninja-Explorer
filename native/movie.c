/* Video and sound of the movies, over the FFmpeg libraries that are in une/ffmpeg. The containers of the games are read and
   written in Python (une/movies.py), here are only the codecs, the files of the computer and MP4. */
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/imgutils.h>
#include <libavutil/opt.h>
#include <libswresample/swresample.h>
#include <libswscale/swscale.h>

#define API __declspec(dllexport)
typedef int (*Packet)(const uint8_t *data, int size, int key);
typedef int (*Progress)(double done);

/* Pictures in order, from the units of a stream in memory or from a file. */
typedef struct {
    AVCodecContext *c;
    AVFormatContext *f;
    int stream;
    const uint8_t *data;       /* belongs to the caller */
    const int64_t *at, *pts;   /* count + 1 positions, times in 1/90000 s */
    int count, next;
    AVPacket *p;
    AVFrame *fr;
    double time;
    struct SwsContext *sws;
} Source;

static void src_free(Source *s) {
    if (!s) return;
    avcodec_free_context(&s->c);
    if (s->f) avformat_close_input(&s->f);
    av_packet_free(&s->p);
    av_frame_free(&s->fr);
    sws_freeContext(s->sws);
    av_free(s);
}

static Source *src_new(void) {
    Source *s = av_mallocz(sizeof *s);
    av_log_set_level(AV_LOG_QUIET);
    s->p = av_packet_alloc();
    s->fr = av_frame_alloc();
    return s;
}

API void mv_close(Source *s) { src_free(s); }

API Source *mv_open(int h264, const uint8_t *data, const int64_t *at, const int64_t *pts, int count) {
    Source *s = src_new();
    const AVCodec *k = avcodec_find_decoder(h264 ? AV_CODEC_ID_H264 : AV_CODEC_ID_MPEG2VIDEO);
    s->c = k ? avcodec_alloc_context3(k) : NULL;
    if (s->c) s->c->pkt_timebase = (AVRational){1, 90000};
    if (!s->c || avcodec_open2(s->c, k, NULL) < 0) { src_free(s); return NULL; }
    s->data = data; s->at = at; s->pts = pts; s->count = count;
    return s;
}

/* A file of the computer. audio: 0 for the video, 1 for its main sound, 2 + n for the sound number n (or the main one when there is no such).
 * size: width, height, 1000 * display aspect, sound streams */
API Source *mv_open_file(const char *path, int audio, int *size, double *seconds) {
    Source *s = src_new();
    const AVCodec *k = NULL;
    AVStream *st;
    if (avformat_open_input(&s->f, path, NULL, NULL) < 0 || avformat_find_stream_info(s->f, NULL) < 0) goto bad;
    s->stream = av_find_best_stream(s->f, audio ? AVMEDIA_TYPE_AUDIO : AVMEDIA_TYPE_VIDEO, -1, -1, &k, 0);
    if (audio > 1) {
        int n = audio - 2;
        for (unsigned i = 0; i < s->f->nb_streams; i++) {
            const AVCodecParameters *q = s->f->streams[i]->codecpar;
            if (q->codec_type == AVMEDIA_TYPE_AUDIO && !n-- && avcodec_find_decoder(q->codec_id)) {
                s->stream = i;
                k = avcodec_find_decoder(q->codec_id);
            }
        }
    }
    if (s->stream < 0 || !k) goto bad;
    st = s->f->streams[s->stream];
    s->c = avcodec_alloc_context3(k);
    avcodec_parameters_to_context(s->c, st->codecpar);
    s->c->pkt_timebase = st->time_base;
    if (avcodec_open2(s->c, k, NULL) < 0) goto bad;
    for (unsigned i = 0; i < s->f->nb_streams; i++) if ((int)i != s->stream) s->f->streams[i]->discard = AVDISCARD_ALL;
    if (!audio) {
        AVRational r = av_guess_sample_aspect_ratio(s->f, st, NULL);
        size[0] = st->codecpar->width;
        size[1] = st->codecpar->height;
        if (!size[0] || !size[1]) goto bad;
        size[2] = (int)(1000.0 * size[0] / size[1] * (r.num > 0 && r.den > 0 ? av_q2d(r) : 1) + .5);
        size[3] = 0;
        for (unsigned i = 0; i < s->f->nb_streams; i++) size[3] += s->f->streams[i]->codecpar->codec_type == AVMEDIA_TYPE_AUDIO;
    }
    *seconds = s->f->duration > 0 ? s->f->duration / 1e6 : 0;
    return s;
bad:
    src_free(s);
    return NULL;
}

/* 1: there is a picture in s->fr. 0: end */
static int src_next(Source *s) {
    for (;;) {
        int r = avcodec_receive_frame(s->c, s->fr);
        if (r >= 0) {
            int64_t t = s->fr->best_effort_timestamp;
            if (s->f) {
                AVRational b = s->f->streams[s->stream]->time_base;
                double zero = s->f->start_time != AV_NOPTS_VALUE ? s->f->start_time / 1e6 : 0;
                if (t != AV_NOPTS_VALUE) s->time = t * av_q2d(b) - zero;
            } else if (t != AV_NOPTS_VALUE) s->time = t / 90000.0;
            return 1;
        }
        if (r == AVERROR_EOF) return 0;
        if (s->f) {
            r = av_read_frame(s->f, s->p);
            if (r < 0) {
                if (s->next++) return 0;
                avcodec_send_packet(s->c, NULL);
                continue;
            }
            if (s->p->stream_index == s->stream) avcodec_send_packet(s->c, s->p);
            av_packet_unref(s->p);
        } else if (s->next < s->count) {
            int i = s->next++, n = (int)(s->at[i + 1] - s->at[i]);
            if (av_new_packet(s->p, n) < 0) return 0;
            memcpy(s->p->data, s->data + s->at[i], n);
            s->p->pts = s->pts[i];
            avcodec_send_packet(s->c, s->p);
            av_packet_unref(s->p);
        } else if (s->next == s->count) {
            s->next++;
            avcodec_send_packet(s->c, NULL);
        } else return 0;
    }
}

/* Continue from a unit that does not need the ones before */
API void mv_seek(Source *s, int unit) {
    avcodec_flush_buffers(s->c);
    s->next = unit;
}

API int mv_next(Source *s, double *time) {
    int r = src_next(s);
    *time = s->time;
    return r;
}

/* The picture of the last mv_next, RGB */
API int mv_picture(Source *s, int w, int h, uint8_t *out) {
    uint8_t *d[4] = {out};
    int step[4] = {w * 3};
    AVFrame *f = s->fr;
    s->sws = sws_getCachedContext(s->sws, f->width, f->height, f->format, w, h, AV_PIX_FMT_RGB24, SWS_BILINEAR | SWS_ACCURATE_RND, NULL, NULL, NULL);
    if (!s->sws) return -1;
    return sws_scale(s->sws, (const uint8_t *const *)f->data, f->linesize, 0, f->height, d, step);
}

/* ------------------------------------------------------------ sound */

/* ATRAC3+ frames of the same size, without headers -> 16 bit. Returns samples per channel. */
API int64_t atrac3p(const uint8_t *b, int64_t size, int block, int rate, int channels, int16_t *out, int64_t room) {
    const AVCodec *k = avcodec_find_decoder(AV_CODEC_ID_ATRAC3P);
    AVCodecContext *c = k ? avcodec_alloc_context3(k) : NULL;
    AVPacket *p = av_packet_alloc();
    AVFrame *f = av_frame_alloc();
    int64_t n = -1;
    av_log_set_level(AV_LOG_QUIET);
    if (!c) goto end;
    c->sample_rate = rate;
    c->block_align = block;
    av_channel_layout_default(&c->ch_layout, channels);
    if (avcodec_open2(c, k, NULL) < 0) goto end;
    n = 0;
    for (int64_t i = 0; i + block <= size && n + 2048 <= room; i += block) {
        int ok = 0;
        if (av_new_packet(p, block) < 0) break;
        memcpy(p->data, b + i, block);
        if (avcodec_send_packet(c, p) >= 0)
            while (avcodec_receive_frame(c, f) >= 0) {
                for (int s = 0; s < f->nb_samples && n + s < room; s++)
                    for (int j = 0; j < channels; j++) {
                        float v = ((float *)f->extended_data[j])[s] * 32768.f;
                        out[(n + s) * channels + j] = (int16_t)(v > 32767 ? 32767 : v < -32768 ? -32768 : lrintf(v));
                    }
                n += f->nb_samples;
                ok = 1;
            }
        av_packet_unref(p);
        if (!ok) {
            memset(out + n * channels, 0, 2048 * channels * 2);
            n += 2048;
        }
    }
end:
    avcodec_free_context(&c);
    av_packet_free(&p);
    av_frame_free(&f);
    return n;
}

/* Sound of a file of the computer as 16 bit, from the time 0 of the file. The result is freed with mv_free. */
API int64_t mv_sound(Source *s, int rate, int channels, int16_t **out) {
    SwrContext *w = NULL;
    AVChannelLayout to;
    int64_t n = 0, room = 0;
    int first = 1;
    *out = NULL;
    av_channel_layout_default(&to, channels);
    for (;;) {
        int more = src_next(s), need;
        uint8_t *d[1];
        if (more && !w) {
            if (swr_alloc_set_opts2(&w, &to, AV_SAMPLE_FMT_S16, rate, &s->fr->ch_layout, s->fr->format, s->fr->sample_rate, 0, NULL) < 0 || swr_init(w) < 0) { n = -1; break; }
        }
        if (!w) break;
        need = more ? swr_get_out_samples(w, s->fr->nb_samples) : 65536;
        if (first && s->time > 0 && s->time < 3600) need += (int)(s->time * rate);
        if (n + need > room) {
            room = (n + need) * 3 / 2;
            if (av_reallocp(out, room * channels * 2) < 0) { n = -1; break; }
        }
        if (first && s->time > 0 && s->time < 3600) {
            int gap = (int)(s->time * rate);
            memset(*out, 0, (size_t)gap * channels * 2);
            n = gap;
        }
        first = 0;
        d[0] = (uint8_t *)(*out + n * channels);
        need = swr_convert(w, d, (int)(room - n), more ? (const uint8_t **)s->fr->extended_data : NULL, more ? s->fr->nb_samples : 0);
        if (need > 0) n += need;
        if (!more) break;
    }
    swr_free(&w);
    return n;
}

API void mv_free(void *p) { av_free(p); }

/* ------------------------------------------------------------ encoding */

typedef struct { int w, h, num, den, bitrate, gop, aspect; } Format;   /* aspect: 1000 * display aspect of the picture */

static AVCodecContext *encoder(int h264, const Format *q, int global) {
    const AVCodec *k = h264 ? avcodec_find_encoder_by_name("h264_mf") : avcodec_find_encoder(AV_CODEC_ID_MPEG2VIDEO);
    AVCodecContext *c = k ? avcodec_alloc_context3(k) : NULL;
    if (!c) return NULL;
    c->width = q->w;
    c->height = q->h;
    c->time_base = (AVRational){q->den, q->num};
    c->framerate = (AVRational){q->num, q->den};
    c->gop_size = q->gop;
    c->max_b_frames = 0;
    c->bit_rate = q->bitrate;
    c->color_range = AVCOL_RANGE_MPEG;
    c->pix_fmt = h264 ? AV_PIX_FMT_NV12 : AV_PIX_FMT_YUV420P;
    av_reduce(&c->sample_aspect_ratio.num, &c->sample_aspect_ratio.den, (int64_t)q->aspect * q->h, 1000LL * q->w, 4095);
    if (global) c->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
    if (h264) {
        c->profile = AV_PROFILE_H264_MAIN;
        av_opt_set(c->priv_data, "rate_control", "pc_vbr", 0);
        av_opt_set(c->priv_data, "scenario", "archive", 0);
        c->rc_max_rate = q->bitrate * 2LL;
    } else {
        c->rc_max_rate = q->bitrate * 3LL / 2;
        c->rc_buffer_size = 1835008;
        c->intra_dc_precision = 0;
        c->thread_count = 1;
        c->mb_decision = FF_MB_DECISION_RD;
    }
    if (avcodec_open2(c, k, NULL) < 0) avcodec_free_context(&c);
    return c;
}

/* Picture of the source inside a frame of the size of the encoder, with black at the sides when the shape is not the same */
static int fit(Source *s, AVFrame *o, const Format *q, double shape) {
    double want = q->aspect / 1000.0;
    int w = q->w, h = q->h, x, y;
    uint8_t *d[4] = {0};
    if (shape > want * 1.01) h = (int)(q->h * want / shape / 2 + .5) * 2;
    else if (shape < want / 1.01) w = (int)(q->w * shape / want / 2 + .5) * 2;
    x = (q->w - w) / 4 * 2;
    y = (q->h - h) / 4 * 2;
    s->sws = sws_getCachedContext(s->sws, s->fr->width, s->fr->height, s->fr->format, w, h, o->format, SWS_BICUBIC | SWS_ACCURATE_RND, NULL, NULL, NULL);
    if (!s->sws || av_frame_make_writable(o) < 0) return -1;
    memset(o->data[0], 16, (size_t)o->linesize[0] * q->h);
    memset(o->data[1], 128, (size_t)o->linesize[1] * q->h / 2);
    d[0] = o->data[0] + y * o->linesize[0] + x;
    if (o->format == AV_PIX_FMT_NV12) d[1] = o->data[1] + y / 2 * o->linesize[1] + x;
    else {
        memset(o->data[2], 128, (size_t)o->linesize[2] * q->h / 2);
        d[1] = o->data[1] + y / 2 * o->linesize[1] + x / 2;
        d[2] = o->data[2] + y / 2 * o->linesize[2] + x / 2;
    }
    if (sws_scale(s->sws, (const uint8_t *const *)s->fr->data, s->fr->linesize, 0, s->fr->height, d, o->linesize) < 0) return -1;
    /* the scaler writes some columns more than the width */
    for (int i = 0; i < 3 && o->data[i]; i++) {
        int wide = o->format == AV_PIX_FMT_NV12 && i, half = i && !wide, end = (x + w) >> half, all = q->w >> half;
        for (int j = 0; end < all && j < q->h >> !!i; j++) memset(o->data[i] + j * o->linesize[i] + end, i ? 128 : 16, all - end);
    }
    return 0;
}

typedef struct { AVFormatContext *f; AVStream *st; Packet call; } Out;

static int drain(AVCodecContext *c, AVPacket *p, Out *o) {
    int r;
    while ((r = avcodec_receive_packet(c, p)) >= 0) {
        if (o->call) r = o->call(p->data, p->size, !!(p->flags & AV_PKT_FLAG_KEY)) ? 0 : -1;
        else {
            if (!p->duration) p->duration = 1;
            av_packet_rescale_ts(p, c->codec_type == AVMEDIA_TYPE_VIDEO ? c->time_base : (AVRational){1, c->sample_rate}, o->st->time_base);
            p->stream_index = o->st->index;
            r = av_interleaved_write_frame(o->f, p);
        }
        av_packet_unref(p);
        if (r < 0) return -1;
    }
    return r == AVERROR(EAGAIN) || r == AVERROR_EOF ? 0 : -1;
}

/* All the pictures of a source at a constant rate, starting with the one of the time 'zero'. Returns how many. */
static int encode(Source *s, AVCodecContext *c, const Format *q, double shape, double zero, int limit, Out *o, Progress tell) {
    AVFrame *f = av_frame_alloc();
    AVPacket *p = av_packet_alloc();
    double step = (double)q->den / q->num;
    int n = 0, r = -1, more;
    f->format = c->pix_fmt;
    f->width = q->w;
    f->height = q->h;
    if (av_frame_get_buffer(f, 0) < 0) goto end;
    more = src_next(s);
    while (more && n < limit) {
        double now;
        if (fit(s, f, q, shape) < 0) goto end;
        now = s->time;
        more = src_next(s);
        if (more && s->time <= now) s->time = now + step;
        /* this picture is on the screen until the next one */
        for (int again = !more && !n; n < limit && (more ? zero + (n + .5) * step < s->time : again || zero + (n - .5) * step < now); again = 0) {
            if (av_frame_make_writable(f) < 0) goto end;
            f->pts = n++;
            f->pict_type = AV_PICTURE_TYPE_NONE;
            if (avcodec_send_frame(c, f) < 0 || drain(c, p, o) < 0) goto end;
            if (tell && !(n & 7) && !tell(n * step)) goto end;
        }
    }
    avcodec_send_frame(c, NULL);
    if (drain(c, p, o) < 0) goto end;
    r = n;
end:
    av_frame_free(&f);
    av_packet_free(&p);
    return r;
}

API int mv_encode(Source *s, int h264, const Format *q, double shape, int limit, Packet call, Progress tell) {
    Out o = {NULL, NULL, call};
    AVCodecContext *c = encoder(h264, q, 0);
    int n;
    if (!c) return -2;
    n = encode(s, c, q, shape, 0, limit, &o, tell);
    avcodec_free_context(&c);
    return n;
}

/* ------------------------------------------------------------ MP4 */

/* H.264 is copied, MPEG-2 is encoded again. The sound starts 'late' seconds after the first picture. */
API int mv_mp4(Source *s, int h264, const int64_t *dts, const uint8_t *keys, const Format *q, const char *path,
               const int16_t *pcm, int64_t samples, int rate, int channels, double late, Progress tell) {
    AVFormatContext *f = NULL;
    AVCodecContext *v = NULL, *a = NULL;
    AVStream *sv, *sa = NULL;
    AVFrame *fr = NULL;
    AVPacket *p = av_packet_alloc();
    int r = -1;
    int64_t zero = s->count ? s->pts[0] : 0;
    for (int i = 0; i < s->count; i++) if (s->pts[i] < zero) zero = s->pts[i];
    if (avformat_alloc_output_context2(&f, NULL, "mp4", path) < 0) goto end;
    sv = avformat_new_stream(f, NULL);
    if (h264) {
        AVCodecParameters *k = sv->codecpar;
        int n = (int)FFMIN(s->at[1] - s->at[0], 1024);
        k->codec_type = AVMEDIA_TYPE_VIDEO;
        k->codec_id = AV_CODEC_ID_H264;
        k->width = q->w;
        k->height = q->h;
        k->extradata = av_mallocz(n + AV_INPUT_BUFFER_PADDING_SIZE);
        memcpy(k->extradata, s->data, n);
        k->extradata_size = n;
        sv->time_base = (AVRational){1, 90000};
        sv->avg_frame_rate = (AVRational){q->num, q->den};
    } else {
        v = encoder(1, q, 1);
        if (!v) { r = -2; goto end; }
        avcodec_parameters_from_context(sv->codecpar, v);
        sv->sample_aspect_ratio = v->sample_aspect_ratio;
        sv->time_base = v->time_base;
    }
    if (samples > 0) {
        const AVCodec *k = avcodec_find_encoder(AV_CODEC_ID_AAC);
        a = avcodec_alloc_context3(k);
        a->sample_fmt = AV_SAMPLE_FMT_FLTP;
        a->sample_rate = rate;
        a->bit_rate = 96000 * channels;
        a->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
        av_channel_layout_default(&a->ch_layout, channels);
        if (avcodec_open2(a, k, NULL) < 0) goto end;
        sa = avformat_new_stream(f, NULL);
        avcodec_parameters_from_context(sa->codecpar, a);
        sa->time_base = (AVRational){1, rate};
    }
    if (avio_open(&f->pb, path, AVIO_FLAG_WRITE) < 0 || avformat_write_header(f, NULL) < 0) goto end;
    if (a) {
        /* the sound first: the muxer keeps it in memory until the pictures come */
        Out o = {f, sa, NULL};
        int64_t skip = late < 0 ? (int64_t)(-late * rate) : 0, wait = late > 0 ? (int64_t)(late * rate) : 0;
        fr = av_frame_alloc();
        fr->format = a->sample_fmt;
        fr->nb_samples = a->frame_size;
        fr->sample_rate = rate;
        av_channel_layout_copy(&fr->ch_layout, &a->ch_layout);
        if (av_frame_get_buffer(fr, 0) < 0) goto end;
        f->max_interleave_delta = 0;
        for (int64_t i = 0; i < samples - skip + wait; i += a->frame_size) {
            if (av_frame_make_writable(fr) < 0) goto end;
            for (int j = 0; j < channels; j++)
                for (int n = 0; n < a->frame_size; n++) {
                    int64_t x = i + n - wait + skip;
                    ((float *)fr->data[j])[n] = i + n >= wait && x < samples ? pcm[x * channels + j] / 32768.f : 0;
                }
            fr->pts = i;
            if (avcodec_send_frame(a, fr) < 0 || drain(a, p, &o) < 0) goto end;
        }
        avcodec_send_frame(a, NULL);
        if (drain(a, p, &o) < 0) goto end;
    }
    if (h264)
        for (int i = 0; i < s->count; i++) {
            int n = (int)(s->at[i + 1] - s->at[i]);
            if (av_new_packet(p, n) < 0) goto end;
            memcpy(p->data, s->data + s->at[i], n);
            p->pts = s->pts[i] - zero;
            p->dts = dts[i] - zero;
            p->duration = 90000LL * q->den / q->num;
            p->stream_index = sv->index;
            if (keys[i]) p->flags |= AV_PKT_FLAG_KEY;
            av_packet_rescale_ts(p, (AVRational){1, 90000}, sv->time_base);
            if (av_interleaved_write_frame(f, p) < 0) goto end;
            if (tell && !(i & 63) && !tell((p->pts) / 90000.0)) goto end;
        }
    else {
        Out o = {f, sv, NULL};
        if (encode(s, v, q, q->aspect / 1000.0, zero / 90000.0, INT_MAX, &o, tell) < 0) goto end;
    }
    r = av_write_trailer(f) < 0 ? -1 : 0;
end:
    if (f && f->pb) avio_closep(&f->pb);
    avformat_free_context(f);
    avcodec_free_context(&v);
    avcodec_free_context(&a);
    av_frame_free(&fr);
    av_packet_free(&p);
    return r;
}
