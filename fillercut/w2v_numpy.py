"""The word-timing model (wav2vec2-base-960h) run with numpy alone (16 Dec 2026).

Used by the self-contained Mac app, so it doesn't need PyTorch (about 600 MB).
Same weights (float32), same layers as the PyTorch model in align.py:
7 convolutions -> feature projection -> positional convolution -> 12 transformer
layers (post-norm) -> letter scores. tests/test_w2v_numpy.py checks it against
PyTorch on real audio.

  fold(model.safetensors, out.npz)  once, when building the app (folds weight norm)
  Wav2Vec2(out.npz)                 load
  log_probs(model, audio)           letter log-probabilities per 20 ms frame
"""
import numpy as np

KERNELS = (10, 3, 3, 3, 3, 2, 2)
STRIDES = (5, 2, 2, 2, 2, 2, 2)
HEADS, LAYERS, EPS = 12, 12, 1e-5
POS_K, POS_GROUPS = 128, 16
P = "wav2vec2."


def fold(safetensors_path, out_path):
    """Save the weights as one .npz, with the positional conv's weight norm folded in."""
    from safetensors.numpy import load_file
    w = load_file(str(safetensors_path))
    g = w.pop(P + "encoder.pos_conv_embed.conv.weight_g")
    v = w.pop(P + "encoder.pos_conv_embed.conv.weight_v")
    norm = np.sqrt((v.astype(np.float64) ** 2).sum(axis=(0, 1), keepdims=True))
    w[P + "encoder.pos_conv_embed.conv.weight"] = (g * (v / norm)).astype(np.float32)
    w = {k: x for k, x in w.items() if not k.endswith("masked_spec_embed")}
    np.savez(str(out_path), **w)


class Wav2Vec2:
    def __init__(self, npz_path):
        z = np.load(str(npz_path))
        self.w = {k: z[k] for k in z.files}


def _erf(x):
    # Abramowitz & Stegun 7.1.26 (error < 1.5e-7, at float32 precision)
    s = np.sign(x)
    a = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * a)
    y = 1.0 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t
               + 0.254829592) * t * np.exp(-a * a)
    return s * y


def _gelu(x):
    x64 = x.astype(np.float64)
    return (0.5 * x64 * (1.0 + _erf(x64 / np.sqrt(2.0)))).astype(np.float32)


def _layer_norm(x, g, b):  # over the last axis
    m = x.mean(-1, keepdims=True)
    v = ((x - m) ** 2).mean(-1, keepdims=True)
    return (x - m) / np.sqrt(v + EPS) * g + b


def _conv(x, w, stride):
    """x (C, T), w (O, C, K) -> (O, T') with no padding."""
    o, c, k = w.shape
    n = (x.shape[1] - k) // stride + 1
    out = np.zeros((o, n), dtype=np.float32)
    for j in range(k):
        out += w[:, :, j] @ x[:, j:j + stride * (n - 1) + 1:stride]
    return out


def logits(model, audio):
    w = model.w
    x = np.asarray(audio, dtype=np.float32)
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)            # the processor's normalising
    h = x[None, :]
    for i, (k, s) in enumerate(zip(KERNELS, STRIDES)):
        h = _conv(h, w[P + f"feature_extractor.conv_layers.{i}.conv.weight"], s)
        if i == 0:                                           # group norm, one group per channel
            m = h.mean(1, keepdims=True)
            v = ((h - m) ** 2).mean(1, keepdims=True)
            h = (h - m) / np.sqrt(v + EPS)
            h = h * w[P + "feature_extractor.conv_layers.0.layer_norm.weight"][:, None] \
                + w[P + "feature_extractor.conv_layers.0.layer_norm.bias"][:, None]
        h = _gelu(h)
    h = h.T                                                  # (T, 512)
    h = _layer_norm(h, w[P + "feature_projection.layer_norm.weight"], w[P + "feature_projection.layer_norm.bias"])
    h = h @ w[P + "feature_projection.projection.weight"].T + w[P + "feature_projection.projection.bias"]

    # positional convolution: grouped, padding 64, last frame dropped
    pw, pb = w[P + "encoder.pos_conv_embed.conv.weight"], w[P + "encoder.pos_conv_embed.conv.bias"]
    T, D = h.shape
    xp = np.pad(h.T, ((0, 0), (POS_K // 2, POS_K // 2)))
    gs = D // POS_GROUPS
    pos = np.empty((D, T), dtype=np.float32)
    for g in range(POS_GROUPS):
        win = np.lib.stride_tricks.sliding_window_view(xp[g * gs:(g + 1) * gs], POS_K, axis=1)[:, :T]
        cols = win.transpose(1, 0, 2).reshape(T, gs * POS_K)
        pos[g * gs:(g + 1) * gs] = (cols @ pw[g * gs:(g + 1) * gs].reshape(gs, -1).T).T
    pos += pb[:, None]
    h = h + _gelu(pos).T
    h = _layer_norm(h, w[P + "encoder.layer_norm.weight"], w[P + "encoder.layer_norm.bias"])

    hd = D // HEADS
    for i in range(LAYERS):
        L = P + f"encoder.layers.{i}."
        q = (h @ w[L + "attention.q_proj.weight"].T + w[L + "attention.q_proj.bias"]) * (hd ** -0.5)
        k_ = h @ w[L + "attention.k_proj.weight"].T + w[L + "attention.k_proj.bias"]
        v_ = h @ w[L + "attention.v_proj.weight"].T + w[L + "attention.v_proj.bias"]
        q, k_, v_ = (a.reshape(T, HEADS, hd).transpose(1, 0, 2) for a in (q, k_, v_))
        sc = q @ k_.transpose(0, 2, 1)
        sc = np.exp(sc - sc.max(-1, keepdims=True))
        sc /= sc.sum(-1, keepdims=True)
        att = (sc @ v_).transpose(1, 0, 2).reshape(T, D)
        att = att @ w[L + "attention.out_proj.weight"].T + w[L + "attention.out_proj.bias"]
        h = _layer_norm(h + att, w[L + "layer_norm.weight"], w[L + "layer_norm.bias"])
        ff = _gelu(h @ w[L + "feed_forward.intermediate_dense.weight"].T + w[L + "feed_forward.intermediate_dense.bias"])
        ff = ff @ w[L + "feed_forward.output_dense.weight"].T + w[L + "feed_forward.output_dense.bias"]
        h = _layer_norm(h + ff, w[L + "final_layer_norm.weight"], w[L + "final_layer_norm.bias"])
    return h @ w["lm_head.weight"].T + w["lm_head.bias"]


def log_probs(model, audio):
    z = logits(model, audio).astype(np.float64)
    z -= z.max(1, keepdims=True)
    return (z - np.log(np.exp(z).sum(1, keepdims=True))).astype(np.float32)
