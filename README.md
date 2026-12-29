# Prometheus - A free AI stack. 
(Comparisions are usually bad but think Linux for AI)

Prometheus aims to enable completely open source AI with maximizing control in the hands of the users. 
It lets you select which models to use, and finetune the model with your own data. 

Our Mission: 
1. Super Intelligence is going to change the world as much as electricity, internet and fire did. Current approach to AI, prevents the benefits to society by limiting it to select few people, organizations and countries. If every person in the world has access to the smartest & most capable models, there'd be more discoveries in science, math and everything else. 

2. There's issues with AI companies stealing data, privacy, security and increasing cost through the old get addicted and get them hooked on subscriptions business model.   

3. Safety is an important thing. Everyone should have access to AI but we need to ensure the models are safe and can't be exploited by people with bad intentions. 

Core objectives of the project: 
1. A complete open source AI stack - Model, Training/Finetuning, Agent harness. 
         Our open source model: https://github.com/shubhamcodez/smol
2. Maximizing outcome for local AI users, having a model as good as latest propreitary model is not enough. We aim to bring that to every laptop for free for compressing model size, optimize resource usage and explore methods to find optimized distributed inference. 

## Install

This guide is for **version 0.2.0**. The installer includes the assistant runtime. Python, Node, and Rust are for building from source.

| Computer | File |
| --- | --- |
| Windows Intel | `Prometheus_0.2.0_x64-setup.exe` |
| Windows ARM | `Prometheus_0.2.0_arm64-setup.exe` |
| Linux | The `.deb` or `.AppImage` for amd64 or arm64 | (never tried)
| macOS | The `.dmg` for Apple silicon or Intel | (never tried)

Run that one setup file. It asks whether to install for the current account or for everyone who uses the PC. Choosing everyone asks Windows for administrator approval. No other file is required.


## Contributing

Issues and pull requests are welcome. Please keep it easy to review.

1. Leave secrets out of the repo. That includes `.env`, API keys, and OAuth client secrets.
2. Leave the checked-in tests under `backend/benchmarks/fixtures/*/tests` unchanged. Those files are the benchmark.
3. Describe what you changed and how you checked it. A short note in the pull request is enough.
4. Match the style of the file you touch. Prefer a small patch over rewriting a whole file.

## License - Free usage, no commercialization of product allowed. 
