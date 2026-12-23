#version 330 core

uniform vec2 u_resolution;
uniform vec2 u_origin;
uniform float u_dock;
uniform float u_time;
uniform float u_amp;
uniform int u_state;
uniform float u_boot;
uniform float u_spec;
uniform vec4 u_b0;
uniform vec4 u_b1;
uniform vec4 u_b2;
uniform vec4 u_b3;
uniform float u_karr;
uniform float u_scan;
uniform float u_turbo;
uniform float u_tphase;
uniform float u_flash;
uniform float u_pulse;
uniform vec2 u_gaze;

out vec4 fragColor;

const float TAU = 6.2831853;
const float CELLS = 76.0;

float hash11(float x) {
    return fract(sin(x * 127.1) * 43758.5453);
}

float hash21(vec2 p) {
    p = fract(p * vec2(234.34, 435.345));
    p += dot(p, p + 34.23);
    return fract(p.x * p.y);
}

float noise2(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + vec2(1.0, 0.0));
    float c = hash21(i + vec2(0.0, 1.0));
    float d = hash21(i + vec2(1.0, 1.0));
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

const int DIGITS[10] = int[10](31599, 11415, 29671, 29647, 23497, 31183, 31215, 29257, 31727, 31695);

float glyph(vec2 uv, float seed) {
    if (uv.x < 0.0 || uv.x >= 1.0 || uv.y < 0.0 || uv.y >= 1.0) {
        return 0.0;
    }
    int col = 2 - int(floor(uv.x * 3.0));
    int row = 4 - int(floor(uv.y * 5.0));
    int d = int(floor(seed * 10.0)) % 10;
    return float((DIGITS[d] >> (14 - row * 3 - col)) & 1);
}

float cell_light(vec2 cuv, float seed, float soft) {
    vec2 guv = (cuv - vec2(0.24, 0.13)) / vec2(0.52, 0.74);
    return glyph(guv, seed) * (1.0 - 0.35 * soft);
}

float small_light(vec2 cuv, float seed, float soft, float reach) {
    float sum = 0.0;
    for (int i = 0; i < 16; i++) {
        vec2 off = (vec2(float(i % 4), float(i / 4)) + 0.5) / 4.0 - 0.5;
        sum += cell_light(cuv + off * reach, seed, soft);
    }
    return sum / 16.0;
}

float band_at(int i) {
    vec4 v = i < 4 ? u_b0 : (i < 8 ? u_b1 : (i < 12 ? u_b2 : u_b3));
    int k = i - (i / 4) * 4;
    return k == 0 ? v.x : (k == 1 ? v.y : (k == 2 ? v.z : v.w));
}

float spectrum_height(float x, float amp) {
    float pos = clamp(abs(x) / 0.70, 0.0, 0.999);
    float bf = pos * 15.0;
    int i0 = int(floor(bf));
    float f = fract(bf);
    float b0 = band_at(max(i0 - 1, 0));
    float b1 = band_at(i0);
    float b2 = band_at(min(i0 + 1, 15));
    float b3 = band_at(min(i0 + 2, 15));
    float b = b1 + 0.5 * f * (b2 - b0 + f * (2.0 * b0 - 5.0 * b1 + 4.0 * b2 - b3 + f * (3.0 * (b1 - b2) + b3 - b0)));
    float voiced = max(band_at(2), max(band_at(3), band_at(4)));
    b = max(clamp(b, 0.0, 1.0), voiced * 0.85 * (1.0 - smoothstep(0.05, 0.30, pos)));
    float teeth = pos * 24.0 + (x > 0.0 ? 0.5 : 0.0);
    float tooth = mix(1.0, 1.0 - abs(fract(teeth) - 0.5) * 1.1, smoothstep(0.02, 0.10, pos));
    float speech = sqrt(clamp(amp * 4.0, 0.0, 1.0));
    return pow(b, 0.85) * tooth * 0.66 * (0.30 + 0.70 * speech);
}

float wave_height(float x, float t, float rate) {
    float tick = floor(t * rate);
    float blend = smoothstep(0.0, 1.0, fract(t * rate));
    float h0 = 0.0;
    float h1 = 0.0;
    for (int i = 0; i < 14; i++) {
        float fi = float(i);
        float c0 = (hash11(tick * 3.71 + fi * 5.37) * 2.0 - 1.0) * 0.58;
        float c1 = (hash11((tick + 1.0) * 3.71 + fi * 5.37) * 2.0 - 1.0) * 0.58;
        float a0 = hash11(tick * 7.13 + fi * 1.91);
        float a1 = hash11((tick + 1.0) * 7.13 + fi * 1.91);
        float w = 0.06 + 0.08 * hash11(fi * 9.3 + 2.0);
        h0 = max(h0, a0 * a0 * (1.0 - 0.6 * abs(c0)) * max(0.0, 1.0 - abs(x - c0) / w));
        h1 = max(h1, a1 * a1 * (1.0 - 0.6 * abs(c1)) * max(0.0, 1.0 - abs(x - c1) / w));
    }
    return mix(h0, h1, blend);
}

void main() {
    vec2 p = (gl_FragCoord.xy - u_origin - 0.5 * u_resolution) / (0.5 * min(u_resolution.x, u_resolution.y));
    p *= 1.0 + 0.045 * (1.0 - clamp(u_pulse, 0.0, 1.0));
    float r = length(p);
    float outer_aa = 1.0 - smoothstep(0.972, 0.994, r);
    if (outer_aa <= 0.001) {
        fragColor = vec4(0.0);
        return;
    }
    p -= u_gaze * 0.09 * (1.0 - r);
    r = length(p);

    float flow = 0.35;
    float wave_rate = 5.0;
    float tunnel_gain = 1.0;
    float idle_wave = 0.0;
    vec3 core_tint = vec3(1.0, 0.12, 0.10);
    if (u_state == 2) {
        flow = 0.45;
        core_tint = vec3(1.0, 0.42, 0.12);
        idle_wave = 0.0;
    } else if (u_state == 3 || u_state == 4) {
        flow = 1.60;
        tunnel_gain = 1.30;
        idle_wave = 0.0;
    } else if (u_state == 5) {
        flow = 0.70;
        core_tint = vec3(0.96, 0.10, 0.24);
        idle_wave = 0.0;
    } else if (u_state == 6) {
        wave_rate = 8.0;
        idle_wave = 0.04;
    } else if (u_state == 7) {
        flow = 0.20;
        core_tint = vec3(0.98, 0.52, 0.12);
        idle_wave = 0.0;
    } else if (u_state == 8) {
        flow = 0.12;
        core_tint = vec3(1.0, 0.05, 0.05);
        idle_wave = 0.0;
    }

    float t = u_time;
    float amp = clamp(u_amp, 0.0, 1.0);

    vec2 q = p * (0.78 + 0.30 * r * r);
    float rq = max(length(q), 0.002);
    float ang = atan(q.y, q.x) / TAU + 0.5 + t * 0.004;

    float s = log(rq) * CELLS / TAU + t * flow - u_tphase;
    tunnel_gain *= 1.0 + 1.4 * u_turbo * smoothstep(0.05, 0.25, abs(q.y));
    vec2 cell = vec2(floor(ang * CELLS), floor(s));
    vec2 cuv = vec2(fract(ang * CELLS), fract(s));
    float tick = floor(t * 3.0 + hash21(cell * 0.37) * 6.0);
    float seed = hash21(cell + vec2(tick * 0.17, 0.0));
    float cell_rnd = 0.55 + 0.45 * hash21(cell * 1.31 + 7.0);
    float shrink = smoothstep(0.12, 0.42, rq) * (1.0 - 0.5 * smoothstep(0.80, 1.0, r));
    float soft = 0.20 + 0.14 * (1.0 - smoothstep(0.15, 0.5, rq));
    float reach = u_dock * CELLS / TAU / rq * 2.0 / min(u_resolution.x, u_resolution.y);
    float light = (u_dock > 0.0 ? small_light(cuv, seed, soft, reach) : cell_light(cuv, seed, soft)) * cell_rnd * shrink;

    float lower = smoothstep(0.1, -0.8, q.y);
    vec3 blue_hi = vec3(0.36, 0.44, 1.00);
    vec3 blue_lo = vec3(0.34, 0.22, 0.86);
    vec3 tunnel_col = mix(blue_hi, blue_lo, lower);
    vec3 col = vec3(0.045, 0.028, 0.115) + mix(tunnel_col, vec3(0.45, 0.22, 0.80), 0.4) * 0.12 * shrink;
    col += tunnel_col * light * 1.75 * tunnel_gain * (1.0 - 0.55 * u_boot);

    float depth_fade = smoothstep(0.06, 0.95, rq);
    col *= mix(0.22, 1.0, depth_fade * depth_fade * (3.0 - 2.0 * depth_fade));

    float haze = noise2(q * 2.4 + vec2(t * 0.10, -t * 0.07));
    float haze_mask = (0.35 + 0.65 * haze) * (0.45 + 0.55 * smoothstep(0.9, -0.4, q.x + 0.3 * q.y)) * smoothstep(0.98, 0.4, r);
    col += vec3(0.52, 0.14, 0.50) * haze_mask * 0.46;
    float lobes = noise2(q * 1.3 + vec2(t * 0.05, t * 0.03)) * noise2(q * 1.9 - vec2(t * 0.04, 0.0) + 5.0);
    col += vec3(0.58, 0.24, 0.74) * smoothstep(0.10, 0.50, lobes) * 0.55 * smoothstep(0.98, 0.3, r);

    float drive = max(idle_wave, amp * 0.92);
    float qx = floor(q.x * 40.0) / 40.0;
    float spec_w = clamp(u_spec, 0.0, 1.0);
    float wave_on = smoothstep(0.005, 0.03, max(drive, spec_w));
    float h = mix(wave_height(qx, t, wave_rate) * drive * 1.15, spectrum_height(floor(q.x * 120.0) / 120.0, amp), spec_w);
    h += mix(0.025 * drive, 0.008, spec_w);
    float cap = mix(0.62, 0.74, spec_w);
    h = mix(min(h, cap), cap * (1.0 - exp(-1.25 * h / cap)), spec_w);
    h *= 1.0 - smoothstep(mix(0.62, 0.52, spec_w), mix(0.88, 0.80, spec_w), abs(q.x));
    float ay = abs(q.y);
    float in_wave = (1.0 - smoothstep(h - 0.012, h + 0.012, ay)) * wave_on;
    vec3 red_cell = mix(vec3(1.0, 0.14, 0.18), vec3(0.95, 0.30, 0.70), smoothstep(0.0, 0.45, ay));
    float fill = mix(0.16, 0.30, spec_w);
    vec3 wave_col = red_cell * (light * 1.60 + fill) * (0.85 + 0.35 * amp);
    col = mix(col * (1.0 - 0.7 * in_wave * spec_w), wave_col, in_wave * mix(0.88, 0.94, spec_w));
    float env_rim = in_wave * smoothstep(h - 0.035, h - 0.004, ay) * step(0.02, h);
    col += vec3(1.0, 0.32, 0.48) * env_rim * 0.55 * spec_w;
    col += vec3(0.55, 0.06, 0.18) * in_wave * 0.10;

    float eq = exp(-abs(q.y) * 230.0) * (1.0 - smoothstep(0.86, 0.95, r));
    col += vec3(1.0, 0.20, 0.30) * eq * (0.65 + 0.35 * amp);

    vec2 wp = vec2(abs(q.x) - 0.40, q.y - 0.015);
    float wing_d = length(vec2(wp.x / 0.19, wp.y / (0.085 * (1.0 - 0.6 * clamp(abs(wp.x) / 0.19, 0.0, 1.0)))));
    float talk = sqrt(clamp(amp * 4.0, 0.0, 1.0)) * spec_w;
    float wing_on = (1.0 - spec_w) * (1.0 - 0.5 * amp) * (1.0 - clamp(u_scan, 0.0, 1.0));
    float wing = smoothstep(1.0, 0.25, wing_d) * wing_on;
    col = mix(col, vec3(0.88, 0.69, 1.0), wing * 0.60);
    col += vec3(0.95, 0.85, 1.0) * smoothstep(0.5, 0.0, wing_d) * 0.25 * wing_on;

    float pulse = 1.0 + 0.04 * sin(t * 2.4) + 0.38 * amp;
    float cr = length(q) / pulse;
    float halo = exp(-cr * (9.0 + 4.0 * talk + 8.0 * u_karr)) * (0.55 + 0.70 * amp) * (1.0 - 0.3 * talk) * (1.0 - 0.45 * u_karr);
    float core = 1.0 - smoothstep(0.030, 0.125, cr);
    col += core_tint * halo;
    col = mix(col, core_tint * 1.10 + vec3(0.12, 0.03, 0.03), core);
    col += vec3(1.0, 0.60, 0.55) * exp(-pow(cr / 0.045, 2.0)) * (0.18 + 0.30 * amp);

    if (u_boot > 0.005) {
        float sweep_x = sin(t * 4.2) * 0.78;
        float trail = sweep_x - sin((t - 0.08) * 4.2) * 0.78;
        float dx = p.x - sweep_x;
        float beam = exp(-abs(dx) * 4.0) * (dx * trail < 0.0 ? 1.0 : 0.45) * exp(-abs(p.y) * 10.0);
        col += vec3(1.0, 0.12, 0.16) * beam * u_boot * 1.6;
    }

    float bloom = clamp(u_turbo * u_turbo * u_turbo, 0.0, 1.0);
    col += vec3(1.0, 0.45, 0.55) * bloom * exp(-length(q) * 3.5) * 0.35;
    col = mix(col, vec3(1.0, 0.957, 0.94), clamp(bloom * exp(-length(q) * 9.0) + u_flash * exp(-pow(length(q) / 0.22, 2.0)), 0.0, 1.0));
    col += vec3(1.0, 0.96, 0.94) * u_flash * 0.22;
    col += vec3(0.55, 0.30, 1.0) * u_turbo * smoothstep(0.15, 0.85, rq) * 0.22;
    if (u_turbo > 0.005) {
        float lane = floor(ang * 180.0);
        float pick = step(0.62, hash21(vec2(lane, 3.1)));
        float run = fract(log(rq) * 1.4 - u_tphase * 0.11 + hash21(vec2(lane, 9.7)));
        float len = 0.12 + 0.55 * rq;
        float streak = pick * smoothstep(1.0 - len, 1.0, run) * (1.0 - smoothstep(0.985, 1.0, run)) * smoothstep(0.16, 0.42, rq);
        float thin = 1.0 - smoothstep(0.15, 0.5, abs(fract(ang * 180.0) - 0.5));
        col += vec3(0.85, 0.80, 1.0) * streak * thin * u_turbo * smoothstep(0.08, 0.5, rq) * 1.6;
    }

    if (u_scan > 0.005) {
        col *= 1.0 - u_scan * (0.80 + 0.19 * exp(-length(q) * 5.0));
        float cyc = fract(t / 1.4);
        float tri = 1.0 - abs(cyc * 2.0 - 1.0);
        float sweep = mix(tri, smoothstep(0.0, 1.0, tri), 0.35) * 7.0;
        float heading = cyc < 0.5 ? 1.0 : -1.0;
        vec3 lamps = vec3(0.0);
        for (int i = 0; i < 8; i++) {
            float xi = -0.595 + float(i) * 0.17;
            float d = float(i) - floor(sweep + 0.5);
            float level = d * heading <= 0.0 ? exp(-0.62 * pow(abs(d), 1.25)) : 0.0;
            vec2 lp = abs(p - vec2(xi, 0.0)) - vec2(0.068, 0.040);
            float box = 1.0 - smoothstep(0.0, 0.010, max(lp.x, lp.y));
            float glow = exp(-length(max(lp, 0.0)) * 22.0);
            lamps += vec3(1.0, 0.06, 0.08) * (box * (0.10 + 1.9 * level) + glow * level * 0.55);
        }
        col += lamps * u_scan;
    }


    col *= mix(1.0, 0.45, smoothstep(0.62, 0.97, r));
    float rim_a = atan(p.y, p.x);
    float rim = exp(-pow((r - 0.915) * 26.0, 2.0));
    col += vec3(0.62, 0.20, 0.55) * rim * smoothstep(0.0, 1.0, sin(rim_a + 2.2)) * 0.45;
    col += vec3(0.40, 0.60, 1.00) * rim * smoothstep(0.2, 1.0, sin(rim_a - 0.8)) * 0.22;
    col += vec3(0.80, 0.86, 1.0) * exp(-length((p - vec2(-0.32, 0.60)) * vec2(1.4, 3.4)) * 3.0) * 0.16;
    col += vec3(1.0) * exp(-pow(length(p - vec2(-0.30, -0.56)) / 0.022, 2.0)) * 0.75;

    float bezel = smoothstep(0.935, 0.955, r);
    col = mix(col, vec3(0.05, 0.05, 0.07) * (1.0 + 0.6 * smoothstep(-0.6, 0.8, p.y - p.x * 0.5)), bezel);

    float lum = dot(col, vec3(0.30, 0.45, 0.25));
    float hot = clamp((col.r - max(col.g, col.b)) * 2.2, 0.0, 1.0);
    vec3 bronze = vec3(0.36, 0.16, 0.0) * lum * 0.95;
    vec3 gold = mix(vec3(1.0, 0.88, 0.20), vec3(1.0, 0.42, 0.02), exp(-length(q) * 9.0)) * (lum * 1.1 + col.r * 0.85);
    col = mix(col, mix(bronze, gold, hot), 0.90 * clamp(u_karr, 0.0, 1.0));
    col *= 1.0 - 0.6 * clamp(u_karr, 0.0, 1.0) * exp(-pow(length(q) / 0.045, 2.0));

    col = col / (1.0 + col * 0.38);
    fragColor = vec4(col, outer_aa);
}
