import { useEffect, useState } from 'react'
import { client } from '../../apiClient'

export function DeveloperLab() {
  const [tab, setTab] = useState('train')
  const [status, setStatus] = useState(null)
  const [methods, setMethods] = useState([])
  const [evalTasks, setEvalTasks] = useState([])
  const [quantSpecs, setQuantSpecs] = useState(null)
  const [jobs, setJobs] = useState([])
  const [telemetry, setTelemetry] = useState(null)
  const [harness, setHarness] = useState({ 'guardrails.md': '', 'memory.md': '', 'tool_guidance.md': '' })
  const [harnessTab, setHarnessTab] = useState('guardrails.md')
  const [notice, setNotice] = useState('')

  // Finetune / Distill / WSP form state
  const [trainMode, setTrainMode] = useState('train') // train | distill | wsp
  const [modelPath, setModelPath] = useState('Qwen/Qwen2.5-1.5B-Instruct')
  const [teacherModel, setTeacherModel] = useState('Qwen/Qwen2.5-7B-Instruct')
  const [datasetPath, setDatasetPath] = useState('')
  const [method, setMethod] = useState('sft')
  const [maxSteps, setMaxSteps] = useState(100)
  const [lr, setLr] = useState('2e-5')
  const [useLora, setUseLora] = useState(true)
  const [wspSubject, setWspSubject] = useState('mathematics')

  // Eval / Benchmark state
  const [selectedSuite, setSelectedSuite] = useState('gold')
  const [evalMaxSamples, setEvalMaxSamples] = useState(50)

  // Analysis state
  const [analysisMethod, setAnalysisMethod] = useState('pca')
  const [refModel, setRefModel] = useState('')

  // Quantize & Inference simulator state
  const [quantBackend, setQuantBackend] = useState('gguf')
  const [quantBits, setQuantBits] = useState(4)
  const [simModelGb, setSimModelGb] = useState(4.7)
  const [simAccel, setSimAccel] = useState('auto')
  const [simKv, setSimKv] = useState('auto')
  const [simPlan, setSimPlan] = useState(null)

  const refresh = async () => {
    const [st, m, ev, qs, jb, tel, har] = await Promise.allSettled([
      client.devStatus(),
      client.devMethods(),
      client.devEvalTasks(),
      client.devQuantizeSpecs(),
      client.devListJobs(),
      client.getTelemetry(),
      client.devGetHarness(),
    ])
    if (st.status === 'fulfilled') setStatus(st.value)
    if (m.status === 'fulfilled') setMethods(m.value.methods || [])
    if (ev.status === 'fulfilled') setEvalTasks(ev.value.tasks || [])
    if (qs.status === 'fulfilled') setQuantSpecs(qs.value)
    if (jb.status === 'fulfilled') setJobs(jb.value.jobs || [])
    if (tel.status === 'fulfilled') setTelemetry(tel.value)
    if (har.status === 'fulfilled') setHarness(har.value)
  }

  useEffect(() => {
    refresh()
    const timer = window.setInterval(() => {
      client.getTelemetry().then(setTelemetry).catch(() => {})
      client.devListJobs().then((r) => setJobs(r.jobs || [])).catch(() => {})
    }, 3000)
    return () => window.clearInterval(timer)
  }, [])

  const notify = (msg) => {
    setNotice(msg)
    setTimeout(() => setNotice(''), 4000)
  }

  const launchTraining = async (e) => {
    e.preventDefault()
    try {
      if (trainMode === 'distill') {
        const r = await client.devStartDistill({
          dataset_path: datasetPath,
          distillation: { teacher_model: teacherModel, student_model: modelPath, technique: 'sequence' },
          training: { max_steps: Number(maxSteps), use_lora: useLora },
        })
        notify(`Distillation job started: ${r.result?.job_id || 'ok'}`)
      } else if (trainMode === 'wsp') {
        const r = await client.devStartWsp({
          model_path: modelPath,
          subject: wspSubject,
          training: { training_method: 'wsp', wsp_subject: wspSubject },
        })
        notify(`Weight-Space Programming job started: ${r.result?.job_id || 'ok'}`)
      } else {
        const r = await client.devStartTrain({
          model_path: modelPath,
          dataset_path: datasetPath,
          training: {
            training_method: method,
            max_steps: Number(maxSteps),
            learning_rate: Number(lr),
            use_lora: useLora,
          },
        })
        notify(`Training job started: ${r.result?.job_id || 'ok'}`)
      }
      refresh()
    } catch (err) {
      notify(err.message)
    }
  }

  const launchEval = async () => {
    try {
      const isJarvisSuite = ['gold', 'swe', 'general', 'humaneval', 'gsm8k', 'all'].includes(selectedSuite)
      const payload = isJarvisSuite
        ? { suite: selectedSuite }
        : { model_path: modelPath, task_ids: [selectedSuite], max_samples: Number(evalMaxSamples) }
      const r = await client.devStartEval(payload)
      notify(`Evaluation job started: ${r.result?.job_id || 'ok'}`)
      refresh()
    } catch (err) {
      notify(err.message)
    }
  }

  const launchAnalysis = async () => {
    try {
      const r = await client.devStartAnalysis({
        model_path: modelPath,
        dataset_path: datasetPath,
        reference_model_path: refModel,
        analysis: { reducer: analysisMethod, include_attention_entropy: true },
      })
      notify(`Representation analysis started: ${r.result?.job_id || 'ok'}`)
      refresh()
    } catch (err) {
      notify(err.message)
    }
  }

  const launchQuantize = async () => {
    try {
      const r = await client.devStartQuantize({
        model_path: modelPath,
        quantization: { backend: quantBackend, bits: Number(quantBits) },
      })
      notify(`Quantization job started: ${r.result?.job_id || 'ok'}`)
      refresh()
    } catch (err) {
      notify(err.message)
    }
  }

  const runSim = async () => {
    try {
      const r = await client.devPlanInference({
        model_gb: Number(simModelGb),
        preferred_accelerator: simAccel,
        kv_cache_override: simKv,
      })
      setSimPlan(r.launch)
    } catch (err) {
      notify(err.message)
    }
  }

  const saveHarness = async () => {
    await client.devSaveHarness(harnessTab, harness[harnessTab] || '')
    notify(`Saved ${harnessTab}`)
  }

  const latestTel = telemetry?.latest || {}
  const ramPct = latestTel.ram_total_gb ? Math.min(100, Math.round((latestTel.ram_used_gb / latestTel.ram_total_gb) * 100)) : 0

  return (
    <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 0 }}>
      <div className="p5-tabs">
        {[
          ['train', 'Finetune & Distill'],
          ['evals', 'Evals & Benchmarks'],
          ['analysis', 'Representation Analysis'],
          ['deploy', 'Deploy & Inference Engine'],
          ['obs', 'Observability & Harness'],
        ].map(([id, label]) => (
          <button key={id} type="button" className={`p5-tab${tab === id ? ' p5-tab--active' : ''}`} onClick={() => setTab(id)}>
            {label}
          </button>
        ))}
      </div>

      <div className="p5-scroll">
        <div className="p5-container">
          {notice ? (
            <div className="p5-pill p5-pill--accent" style={{ alignSelf: 'flex-start' }}>
              <span className="p5-dot" />
              {notice}
            </div>
          ) : null}

          {/* TAB 1: Post-Training, Distillation & WSP */}
          {tab === 'train' ? (
            <>
              <form className="p5-card" onSubmit={launchTraining}>
                <div className="p5-card__head">
                  <div>
                    <h3 className="p5-card__title">Post-Training Studio</h3>
                    <p className="p5-card__sub">Unified Finetuner core (TRL / PEFT / Unsloth / NPU / Distillation / WSP) dispatched from the C++26 job controller.</p>
                  </div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    {[['train', 'Finetune'], ['distill', 'Distill'], ['wsp', 'Weight-Space (WSP)']].map(([id, label]) => (
                      <button
                        key={id}
                        type="button"
                        className={`p5-btn p5-btn--sm${trainMode === id ? ' p5-btn--primary' : ''}`}
                        onClick={() => setTrainMode(id)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="p5-grid-2">
                  <div className="p5-field">
                    <label className="p5-label">{trainMode === 'distill' ? 'Student Model (HF ID or local path)' : 'Base Model (HF ID or local path)'}</label>
                    <input className="p5-input" value={modelPath} onChange={(e) => setModelPath(e.target.value)} />
                  </div>
                  {trainMode === 'distill' ? (
                    <div className="p5-field">
                      <label className="p5-label">Teacher Model</label>
                      <input className="p5-input" value={teacherModel} onChange={(e) => setTeacherModel(e.target.value)} />
                    </div>
                  ) : trainMode === 'wsp' ? (
                    <div className="p5-field">
                      <label className="p5-label">Target Subject (WSP)</label>
                      <input className="p5-input" value={wspSubject} onChange={(e) => setWspSubject(e.target.value)} placeholder="mathematics, finance, coding..." />
                    </div>
                  ) : (
                    <div className="p5-field">
                      <label className="p5-label">Training Method</label>
                      <select className="p5-select" value={method} onChange={(e) => setMethod(e.target.value)}>
                        {methods.map((m) => (
                          <option key={m.id} value={m.id}>{m.name}</option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>

                <div className="p5-grid-4">
                  <div className="p5-field" style={{ gridColumn: 'span 2' }}>
                    <label className="p5-label">Dataset Path or HF Dataset ID</label>
                    <input className="p5-input" value={datasetPath} onChange={(e) => setDatasetPath(e.target.value)} placeholder="path/to/train.jsonl or preset" />
                  </div>
                  <div className="p5-field">
                    <label className="p5-label">Max Steps</label>
                    <input className="p5-input" type="number" value={maxSteps} onChange={(e) => setMaxSteps(e.target.value)} />
                  </div>
                  <div className="p5-field">
                    <label className="p5-label">Learning Rate</label>
                    <input className="p5-input" value={lr} onChange={(e) => setLr(e.target.value)} />
                  </div>
                </div>

                <div className="p5-card__head">
                  <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 'var(--text-sm)' }}>
                    <input type="checkbox" checked={useLora} onChange={(e) => setUseLora(e.target.checked)} />
                    Enable LoRA adapter (recommended for consumer VRAM)
                  </label>
                  <button type="submit" className="p5-btn p5-btn--primary">
                    Launch {trainMode === 'distill' ? 'Distillation' : trainMode === 'wsp' ? 'WSP Edit Loop' : `${method.toUpperCase()} Run`}
                  </button>
                </div>
              </form>

              <div className="p5-card">
                <div className="p5-card__head">
                  <h3 className="p5-card__title">Active & Recent ML Jobs ({jobs.length})</h3>
                  <button type="button" className="p5-btn p5-btn--sm" onClick={refresh}>Refresh</button>
                </div>
                {jobs.length === 0 ? (
                  <span className="p5-label">No training, eval, or quantization jobs launched yet.</span>
                ) : (
                  jobs.map((j) => (
                    <div key={j.id} className="p5-card" style={{ padding: 12 }}>
                      <div className="p5-card__head">
                        <strong>{j.id} ({j.kind})</strong>
                        <span className="p5-pill">{j.status}</span>
                      </div>
                      {j.error ? <div className="p5-label" style={{ color: 'var(--danger, #c64b4b)' }}>{j.error}</div> : null}
                      {j.logs?.length ? (
                        <pre className="p5-log-box">{j.logs.slice(-10).map((l) => l.message).join('\n')}</pre>
                      ) : null}
                    </div>
                  ))
                )}
              </div>
            </>
          ) : null}

          {/* TAB 2: Evals & Benchmarks */}
          {tab === 'evals' ? (
            <div className="p5-card">
              <h3 className="p5-card__title">Unified Evals & Benchmarking</h3>
              <p className="p5-card__sub">Run JARVIS regression suites (Gold, SWE, HumanEval, GSM8K) or Finetuner model benchmarks (Lighteval, FinanceBench, FLARE).</p>
              <div className="p5-grid-3" style={{ alignItems: 'end' }}>
                <div className="p5-field">
                  <label className="p5-label">Suite / Benchmark</label>
                  <select className="p5-select" value={selectedSuite} onChange={(e) => setSelectedSuite(e.target.value)}>
                    {evalTasks.map((t) => (
                      <option key={t.id} value={t.id}>{t.name} ({t.category})</option>
                    ))}
                  </select>
                </div>
                <div className="p5-field">
                  <label className="p5-label">Max Samples</label>
                  <input className="p5-input" type="number" value={evalMaxSamples} onChange={(e) => setEvalMaxSamples(e.target.value)} />
                </div>
                <button type="button" className="p5-btn p5-btn--primary" onClick={launchEval}>Run Benchmark</button>
              </div>
            </div>
          ) : null}

          {/* TAB 3: Representation Analysis */}
          {tab === 'analysis' ? (
            <div className="p5-card">
              <h3 className="p5-card__title">Representation Analysis (PCA / t-SNE / UMAP / CKA)</h3>
              <p className="p5-card__sub">Extract per-layer hidden states, activation norms, attention entropy, and centered-kernel alignment drift against a reference checkpoint.</p>
              <div className="p5-grid-3" style={{ alignItems: 'end' }}>
                <div className="p5-field">
                  <label className="p5-label">Projection Reducer</label>
                  <select className="p5-select" value={analysisMethod} onChange={(e) => setAnalysisMethod(e.target.value)}>
                    <option value="pca">PCA</option>
                    <option value="tsne">t-SNE</option>
                    <option value="umap">UMAP</option>
                  </select>
                </div>
                <div className="p5-field">
                  <label className="p5-label">Reference Checkpoint (optional drift diff)</label>
                  <input className="p5-input" value={refModel} onChange={(e) => setRefModel(e.target.value)} placeholder="Base model path for CKA/drift" />
                </div>
                <button type="button" className="p5-btn p5-btn--primary" onClick={launchAnalysis}>Extract Representations</button>
              </div>
            </div>
          ) : null}

          {/* TAB 4: Deploy, Quantization & Unified Inference Planner */}
          {tab === 'deploy' ? (
            <>
              <div className="p5-card">
                <h3 className="p5-card__title">Target-Aware Quantization & Compression</h3>
                <div className="p5-grid-3" style={{ alignItems: 'end' }}>
                  <div className="p5-field">
                    <label className="p5-label">Deployment Backend</label>
                    <select className="p5-select" value={quantBackend} onChange={(e) => setQuantBackend(e.target.value)}>
                      {(quantSpecs?.backends || []).map((b) => (
                        <option key={b.id} value={b.id}>{b.name} ({b.output_format})</option>
                      ))}
                    </select>
                  </div>
                  <div className="p5-field">
                    <label className="p5-label">Precision (bits)</label>
                    <select className="p5-select" value={quantBits} onChange={(e) => setQuantBits(e.target.value)}>
                      <option value={4}>4-bit (Q4_K_M / INT4 / AWQ)</option>
                      <option value={8}>8-bit (Q8_0 / INT8)</option>
                    </select>
                  </div>
                  <button type="button" className="p5-btn p5-btn--primary" onClick={launchQuantize}>Quantize Artifact</button>
                </div>
              </div>

              <div className="p5-card">
                <h3 className="p5-card__title">Unified C++26 Inference Budget & MoE Planner</h3>
                <p className="p5-card__sub">Simulate context windows, GPU layer offload, KV-cache dtype, and MoE expert residency before launching.</p>
                <div className="p5-grid-4" style={{ alignItems: 'end' }}>
                  <div className="p5-field">
                    <label className="p5-label">Model Size (GB)</label>
                    <input className="p5-input" type="number" step="0.5" value={simModelGb} onChange={(e) => setSimModelGb(e.target.value)} />
                  </div>
                  <div className="p5-field">
                    <label className="p5-label">Accelerator Override</label>
                    <select className="p5-select" value={simAccel} onChange={(e) => setSimAccel(e.target.value)}>
                      <option value="auto">Auto (best verified)</option>
                      <option value="cuda">NVIDIA CUDA</option>
                      <option value="npu">Qualcomm / Intel NPU</option>
                      <option value="cpu">CPU</option>
                    </select>
                  </div>
                  <div className="p5-field">
                    <label className="p5-label">KV Cache Dtype</label>
                    <select className="p5-select" value={simKv} onChange={(e) => setSimKv(e.target.value)}>
                      <option value="auto">Auto</option>
                      <option value="q8_0">q8_0</option>
                      <option value="k8v4">K8V4 (asymmetric)</option>
                      <option value="f16">f16</option>
                      <option value="fp8">fp8</option>
                    </select>
                  </div>
                  <button type="button" className="p5-btn p5-btn--primary" onClick={runSim}>Compute Plan</button>
                </div>
                {simPlan ? <pre className="p5-log-box">{JSON.stringify(simPlan, null, 2)}</pre> : null}
              </div>
            </>
          ) : null}

          {/* TAB 5: Observability, Native Telemetry & Harness */}
          {tab === 'obs' ? (
            <>
              <div className="p5-card">
                <h3 className="p5-card__title">Live C++26 Hardware Telemetry</h3>
                <div className="p5-grid-4">
                  <div className="p5-kpi">
                    <span className="p5-kpi__label">CPU Utilization</span>
                    <span className="p5-kpi__val">{latestTel.cpu_percent ?? 0}%</span>
                    <div className="p5-bar-track"><div className="p5-bar-fill" style={{ width: `${Math.min(100, latestTel.cpu_percent || 0)}%` }} /></div>
                  </div>
                  <div className="p5-kpi">
                    <span className="p5-kpi__label">System RAM</span>
                    <span className="p5-kpi__val">{latestTel.ram_used_gb ?? 0} / {latestTel.ram_total_gb ?? 0} GB</span>
                    <div className="p5-bar-track"><div className="p5-bar-fill" style={{ width: `${ramPct}%` }} /></div>
                  </div>
                  <div className="p5-kpi">
                    <span className="p5-kpi__label">GPU</span>
                    <span className="p5-kpi__val" style={{ fontSize: 'var(--text-sm)' }}>
                      {latestTel.gpu_available ? latestTel.gpu_name : 'Not detected'}
                    </span>
                  </div>
                  <div className="p5-kpi">
                    <span className="p5-kpi__label">NPU / Accelerator</span>
                    <span className="p5-kpi__val" style={{ fontSize: 'var(--text-sm)' }}>
                      {latestTel.npu_available ? latestTel.npu_name : 'CPU / Standard'}
                    </span>
                  </div>
                </div>
              </div>

              <div className="p5-card">
                <div className="p5-card__head">
                  <h3 className="p5-card__title">Shared Harness Files</h3>
                  <div style={{ display: 'flex', gap: 6 }}>
                    {['guardrails.md', 'memory.md', 'tool_guidance.md'].map((f) => (
                      <button
                        key={f}
                        type="button"
                        className={`p5-btn p5-btn--sm${harnessTab === f ? ' p5-btn--primary' : ''}`}
                        onClick={() => setHarnessTab(f)}
                      >
                        {f}
                      </button>
                    ))}
                  </div>
                </div>
                <textarea
                  className="p5-textarea"
                  value={harness[harnessTab] || ''}
                  onChange={(e) => setHarness((prev) => ({ ...prev, [harnessTab]: e.target.value }))}
                />
                <div>
                  <button type="button" className="p5-btn p5-btn--primary p5-btn--sm" onClick={saveHarness}>Save {harnessTab}</button>
                </div>
              </div>

              <div className="p5-card">
                <h3 className="p5-card__title">Atomic RunManifest Lineage ({status?.manifests?.length ?? 0})</h3>
                <pre className="p5-log-box">
                  {status?.manifests?.length ? JSON.stringify(status.manifests.slice(0, 10), null, 2) : 'No manifests recorded yet.'}
                </pre>
              </div>
            </>
          ) : null}
        </div>
      </div>
    </div>
  )
}
