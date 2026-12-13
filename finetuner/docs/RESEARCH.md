# Research rationale and public evidence

This document distinguishes public evidence from inference. Frontier labs do not publish complete
production recipes, data mixtures, reward systems, or infrastructure. Inferna therefore exposes
method families and composable stages rather than advertising a guessed “OpenAI/xAI/Anthropic recipe.”

## Publicly described post-training patterns

| Organization | Publicly described techniques | Product implication |
|---|---|---|
| OpenAI | InstructGPT describes demonstration SFT, a preference reward model, and PPO. Deliberative alignment describes synthetic specification-aware reasoning data followed by reward-model RL. | Classic RLHF template; custom synthetic-data/distillation stages; verifier/reward hooks. |
| Anthropic | Constitutional AI describes self-critique/revision SFT and reinforcement learning from AI feedback (RLAIF). | Sequence distillation supports critique/revision data; reward stages accept model-based preferences. |
| Google DeepMind | Gemini 1 describes curated prompts, SFT, reward modeling, and RLHF. GKD trains on a mixture that can include student-generated sequences to reduce train/deployment distribution mismatch. | Independent train/distill tools and experimental on-policy GKD with an explicit student-generated fraction. |
| xAI | Public Grok material describes large-scale RL, human feedback, verifiable rewards, model grading, synthetic data, and long-running agentic rollouts. Exact objectives are not disclosed. | Online GRPO/RLOO-style building blocks, external verifier hooks, and long-stage manifests—without claiming method identity. |

Primary sources:

- OpenAI, [Training language models to follow instructions with human feedback](https://arxiv.org/abs/2203.02155)
- OpenAI, [Deliberative alignment](https://openai.com/index/deliberative-alignment/)
- Anthropic, [Constitutional AI: Harmlessness from AI Feedback](https://www.anthropic.com/research/constitutional-ai-harmlessness-from-ai-feedback)
- Google DeepMind, [Gemini: A Family of Highly Capable Multimodal Models](https://deepmind.google/gemini/gemini_1_report.pdf)
- xAI, [Grok 4 model card](https://data.x.ai/2025-08-20-grok-4-model-card.pdf)

## Optimization families

- **SFT** is the stable starting point for demonstrations, instruction following, and teacher-generated
  sequences.
- **Reward model + PPO (classic RLHF)** is appropriate when a learned scalar reward should generalize
  beyond fixed preference pairs, but it is operationally expensive and vulnerable to reward hacking.
- **DPO** directly optimizes chosen/rejected pairs without a separate learned reward model. It is
  simpler than PPO but still depends heavily on pair quality, reference-policy choice, and coverage.
- **KTO** consumes desirable/undesirable binary feedback when pairs are unavailable.
- **ORPO** combines supervised likelihood and a reference-free odds-ratio preference objective. TRL
  currently labels its implementation experimental.
- **GRPO/RLOO** are online methods suited to sampled completions and programmatic/model-based graders.
  They must be monitored for reward exploitation, mode collapse, and divergence from the reference.

The application requires real preference schemas by default. Its synthetic-negative option is clearly
marked research-only because naive corrupted answers create shortcuts and can contaminate conclusions.

## Distillation choices

1. **Sequence-level KD** generates teacher responses and trains the student with SFT. It works across
   unrelated tokenizers and black-box teachers, is easy to audit, and transfers behavior rather than
   the full output distribution.
2. **Forward logit KL** transfers soft token probabilities but requires vocabulary/token alignment and
   simultaneous teacher/student memory.
3. **On-policy GKD** includes student-generated sequences, asking the teacher to score behavior from the
   distribution the student will actually visit. The student-generated fraction is configurable.
4. **Reverse-KL/MiniLLM-style objectives** are mode-seeking and can avoid assigning too much student
   probability to low-probability teacher regions, but may reduce diversity.

Primary sources:

- Kim and Rush, [Sequence-Level Knowledge Distillation](https://arxiv.org/abs/1606.07947)
- Google DeepMind, [On-Policy Distillation of Language Models](https://deepmind.google/research/publications/48050/)
- Gu et al., [MiniLLM: Knowledge Distillation of Large Language Models](https://arxiv.org/abs/2306.08543)

Every generated sequence dataset receives a content digest and manifest with teacher, scope, decoding
parameters, and seed. Domain selection first uses dataset metadata (`domain`, `subject`, `category`,
`topic`, `field`, `tags`) and then transparent keyword matching; it is not an opaque classifier.

## Quantization and device deployment

Quantization is a target-specific accuracy/latency/size tradeoff, not a universal conversion:

- GGUF/llama.cpp supports multiple integer widths and broad CPU, CUDA, HIP, Metal, Vulkan, and SYCL
  backends.
- OpenVINO/NNCF supports INT8 and INT4 weight compression for compatible Intel CPU/GPU devices and
  supported Intel NPUs.
- ONNX Runtime exposes many execution providers, but a generic ONNX INT8 graph is not automatically a
  valid NPU artifact. Qualcomm Hexagon NPU uses an explicit QNN/HTP recipe (QNNExecutionProvider,
  QnnHtp.dll, burst HTP mode). Generic CPU ONNX Runtime and vLLM stay rejected for that target.
- AWQ uses calibration activations and currently targets compatible NVIDIA serving stacks.

Quantization is not the same as serving. An inference engine still has to choose paging, KV-cache
layout, batching, and compilation:

- llama.cpp serves GGUF with explicit context, batch, GPU-layer, flash-attention, and KV-cache-type
  flags. Prefer `q8_0` KV; asymmetric K8V4 (`q8_0` keys + `q4_0` values) needs flash attention.
  Speculative decoding uses `--spec-type` (`ngram-simple`, `ngram-mod`, `draft-mtp`, `draft-simple`, …).
  Prefix reuse uses `--prompt-cache-all` (optional `--prompt-cache` file). Inferna keeps the
  discover-llama-server fallback argv in lockstep with the optimized serve builder.
  It does not consume OpenVINO IR or ONNX graphs.
- Closed cloud APIs do not expose a verify-only interface for client-proposed draft tokens, so
  Inferna’s cloud speculative path is draft-then-verify/rewrite (local draft + remote large model),
  not distribution-preserving speculative decoding against the API ([edge-cloud SD analysis](https://arxiv.org/html/2606.25091)).
- vLLM pages KV cache and applies continuous batching on NVIDIA GPUs. It consumes Hugging Face or AWQ
  weights, not GGUF.
- GGUF I-quants (`IQ4_XS`, …) benefit from an importance matrix (`llama-imatrix`) computed on
  domain calibration text before `llama-quantize --imatrix`.
- MoE checkpoints: llama.cpp `--n-cpu-moe N` keeps experts for the first N layers in system RAM
  while attention stays on GPU (`-ngl 99`). Prefer measuring N with `llama-bench` rather than
  guessing; Inferna seeds N from detected VRAM.
- BitNet / MLX are **not** first-class Inferna engines. Apple Silicon uses llama.cpp Metal GGUF;
  BitNet 1.58-bit and MLX remain optional future stubs (see `docs/INFERENCE_UPGRADE_PLAN.md`).
- TensorRT-LLM builds an ahead-of-time CUDA engine for a fixed max batch and sequence length.
- OpenVINO compiles or caches a device-specific blob for Intel CPU/GPU/NPU from OpenVINO IR.
  Live serve prefers `openvino-genai.LLMPipeline` with a CPU/GPU/NPU device string before HF Transformers.
- ONNX Runtime graph optimization is provider-specific: CPU EP, CUDA EP, DirectML/ROCm, or QNN/HTP.
  Live ONNX serve prefers `onnxruntime-genai` and records a target-aware preferred EP hint.
- Hugging Face TGI is a serving stack, not a portable compiled artifact.

Primary sources:

- [llama.cpp README](https://github.com/ggml-org/llama.cpp/blob/master/README.md)
- [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- OpenVINO, [LLM weight compression](https://docs.openvino.ai/nightly/openvino-workflow/model-optimization-guide/weight-compression.html)
- ONNX Runtime, [Execution Providers](https://onnxruntime.ai/docs/execution-providers/)
- Hugging Face Optimum ONNX, [Quantization](https://huggingface.co/docs/optimum-onnx/en/onnxruntime/usage_guides/quantization)
- [vLLM documentation](https://docs.vllm.ai/)
- [TensorRT-LLM](https://nvidia.github.io/TensorRT-LLM/)
- Hugging Face, [Text Generation Inference](https://huggingface.co/docs/text-generation-inference)

## Representation and activation analysis

Inferna extracts mean- or last-token hidden states from selected layers and provides:

- PCA for deterministic global variance structure
- t-SNE for local-neighborhood exploration (never interpreted as faithful global geometry)
- UMAP as an optional nonlinear neighborhood view
- activation-norm summaries and histograms for scale / distribution checks
- attention entropy when the model/backend exposes attention tensors
- linear CKA for representation similarity across layers
- effective rank (singular-value entropy) as a spectral capacity probe
- label / domain mix and class-centroid distances for data and manifold separation
- optional base-vs-fine-tuned comparison: per-layer CKA, mean-activation cosine drift,
  and NLL / perplexity histogram shift with KL and Wasserstein distances

These diagnostics follow common post-training audit practice (representation CKA, activation drift,
perplexity shift, and latent distribution monitoring used in fine-tune health checks and alignment
audits). They are correlational. Clusters do not prove that a model contains a human-like topic module,
and attention weights are not causal explanations. Sparse autoencoders, feature attribution, activation
patching, and steering interventions are stronger future extensions because they can isolate features
and test causal influence. Anthropic’s public work uses sparse dictionary learning and UMAP feature
neighborhoods at much larger scale: [Towards Monosemanticity](https://transformer-circuits.pub/2023/monosemantic-features/index.html)
and [Scaling Monosemanticity](https://transformer-circuits.pub/2024/scaling-monosemanticity/index.html).

## Dataset size and LoRA rank

Inferna estimates how many fine-tune examples to collect, then the LoRA rank that can store the
uploaded set. Both estimates are mathematical priors. They do not replace a training run.

The dataset-size panel inverts the rectified scaling law from Lin et al., Equation 7:

`L(D) = B / (D_l + D^β) + E`

The paper drops the outer exponent used by earlier scaling laws. `D_l` is pre-learned downstream
data, `β` is the data exponent, `B` sets the loss at `D = 0`, and `E` is the irreducible floor.
The inversion `D* = (B / (L* - E) - D_l) ^ (1/β)` has no finite answer when the target loss is at
or below `E`. Lin et al. fit the four parameters to validation loss on FLAN, WMT19, and Gigaword
for models up to about 7B. They do not publish fits for the checkpoints in this app, and they do
not treat benchmark accuracy as loss. Public scores in `finetuner/recommend/benchmark_grid.json`
only move the prior on `D_l`. An evaluation produced by this app replaces the public cell for that
model. With no target accuracy, the minimum is a 20% cut in excess loss `L - E` and the
recommended size is a 50% cut. A target accuracy uses a monotone map from score to loss and then
the same inversion. The reported range widens when the cell is empty, taken from a base model, or
borrowed from a text sibling.

LoRA rank follows Engram's information bound. Dataset information is the token negative
log-likelihood in bits, `I_θ(D) = -sum log2 P_θ(x_i | x_<i)`. The default path does not run the
model: it multiplies an estimated token count by the same loss prior. One matrix uses
`C(r) ≈ r (sqrt(m) + sqrt(n))^2 / (2 ln 2)` at low rank and the Marchenko-Pastur form of
`E[sum σ_i(Z)^2] / (2 ln 2)` otherwise. A full transformer is not the sum of those matrices.
Engram measured about 1.5 bits per LoRA parameter at one layer and about 3.29 at 24 layers on
Qwen3.5-0.8B, against a single-matrix theory near 1.30. Inferna scales the summed law by that
published depth curve. The chosen rank is the smallest of 1, 2, 4, 8, 16, 32, 64, 128 with
`C(r) ≥ 0.95 I`. Alpha stays at twice the rank. Engram fixed alpha at 256 only so rank would not
change the step size, which would fight this app's existing learning-rate scale.

Primary sources:

- Lin et al., [Selecting Large Language Model to Fine-tune via Rectified Scaling Law](https://arxiv.org/abs/2402.02314)
- Engram, [Predicting LoRA size for any dataset](https://engram.com/blog/lora-size)
