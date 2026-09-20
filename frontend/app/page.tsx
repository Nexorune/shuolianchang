"use client";

import { FormEvent, useEffect, useRef, useState } from "react";

import { AnalysisJob, ApiError, Assist, Feedback, Practice, Recording, apiFetch } from "@/lib/api";
import {
  RecordingManifest,
  clearSession,
  latestManifest,
  rebuildBlob,
  saveManifest,
  storeChunk,
} from "@/lib/recording-db";

type Phase = "create" | "prepare" | "record" | "review" | "processing" | "done";
type RetentionChoice = "keep" | "delete" | null;

const SCENARIOS = [
  { id: "self_intro", icon: "我", name: "自我介绍", description: "让对方快速认识你和你的价值" },
  { id: "work_report", icon: "报", name: "工作汇报", description: "先结论，再进展、风险与下一步" },
  { id: "speech", icon: "讲", name: "主题演讲", description: "把观点讲清楚，也让听众愿意听" },
] as const;

function formatTime(seconds: number) {
  const minutes = Math.floor(seconds / 60).toString().padStart(2, "0");
  const remainder = Math.floor(seconds % 60).toString().padStart(2, "0");
  return `${minutes}:${remainder}`;
}

function chooseMimeType() {
  const choices = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"];
  return choices.find((type) => MediaRecorder.isTypeSupported(type)) ?? "";
}

export default function Home() {
  const [phase, setPhase] = useState<Phase>("create");
  const [scenario, setScenario] = useState("work_report");
  const [title, setTitle] = useState("明天向领导汇报项目进展");
  const [audience, setAudience] = useState("直属领导");
  const [goal, setGoal] = useState("说清楚进展、风险和下一步");
  const [targetMinutes, setTargetMinutes] = useState(3);
  const [requiredPoint, setRequiredPoint] = useState("");
  const [practice, setPractice] = useState<Practice | null>(null);
  const [retention, setRetention] = useState<RetentionChoice>(null);
  const [retentionReady, setRetentionReady] = useState(false);
  const [permissionState, setPermissionState] = useState<"idle" | "testing" | "ready" | "denied">("idle");
  const [deviceLevel, setDeviceLevel] = useState(0);
  const [elapsed, setElapsed] = useState(0);
  const [isPaused, setIsPaused] = useState(false);
  const [assist, setAssist] = useState<Assist | null>(null);
  const [blob, setBlob] = useState<Blob | null>(null);
  const [audioUrl, setAudioUrl] = useState("");
  const [manifest, setManifest] = useState<RecordingManifest | null>(null);
  const [recordingId, setRecordingId] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState("");
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState<Feedback | null>(null);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const sequenceRef = useRef(0);
  const sessionIdRef = useRef("");
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const volumeTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const volumeFramesRef = useRef<number[]>([]);
  const analyserContextRef = useRef<AudioContext | null>(null);

  useEffect(() => {
    queueMicrotask(() => {
      const stored = window.localStorage.getItem("expression-coach-retain-audio");
      if (stored === "keep" || stored === "delete") setRetention(stored);
      setRetentionReady(true);
    });
    latestManifest()
      .then(async (pending) => {
        if (!pending) return;
        const recovered = await rebuildBlob(pending.sessionId, pending.mimeType);
        setManifest(pending);
        setRecordingId(pending.recordingId ?? null);
        setBlob(recovered);
        setAudioUrl(URL.createObjectURL(recovered));
        setRetention(pending.retainAudio ? "keep" : "delete");
        setElapsed(pending.durationSeconds);
        setStatusMessage("发现一段尚未上传的录音，已从本机恢复。你可以继续提交。 ");
        setPhase("review");
      })
      .catch(() => setError("读取本机录音缓存失败，请重新录制。"));
  }, []);

  useEffect(() => () => {
    if (audioUrl) URL.revokeObjectURL(audioUrl);
    streamRef.current?.getTracks().forEach((track) => track.stop());
  }, [audioUrl]);

  function selectRetention(value: Exclude<RetentionChoice, null>) {
    setRetention(value);
    window.localStorage.setItem("expression-coach-retain-audio", value);
  }

  async function createPractice(event: FormEvent) {
    event.preventDefault();
    setError("");
    try {
      const created = await apiFetch<Practice>("/practices", {
        method: "POST",
        body: JSON.stringify({
          scenario_type: scenario,
          title,
          audience,
          goal,
          target_duration_seconds: targetMinutes * 60,
          required_points: requiredPoint.trim() ? [requiredPoint.trim()] : [],
          assist_mode: "both",
        }),
      });
      setPractice(created);
      setPhase("prepare");
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "创建练习失败，请重试。");
    }
  }

  async function testMicrophone() {
    setPermissionState("testing");
    setError("");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const context = new AudioContext();
      const analyser = context.createAnalyser();
      const source = context.createMediaStreamSource(stream);
      source.connect(analyser);
      const data = new Uint8Array(analyser.fftSize);
      const started = Date.now();
      const timer = window.setInterval(() => {
        analyser.getByteTimeDomainData(data);
        const rms = Math.sqrt(data.reduce((sum, value) => sum + Math.pow((value - 128) / 128, 2), 0) / data.length);
        setDeviceLevel(Math.min(1, rms * 5));
        if (Date.now() - started >= 10000) {
          window.clearInterval(timer);
          stream.getTracks().forEach((track) => track.stop());
          void context.close();
          setPermissionState("ready");
        }
      }, 100);
    } catch {
      setPermissionState("denied");
      setError("没有获得麦克风权限。请在浏览器地址栏的权限设置中允许麦克风后重试。 ");
    }
  }

  function beginVolumeSampling(stream: MediaStream) {
    const context = new AudioContext();
    const analyser = context.createAnalyser();
    context.createMediaStreamSource(stream).connect(analyser);
    const data = new Uint8Array(analyser.fftSize);
    analyserContextRef.current = context;
    volumeTimerRef.current = setInterval(() => {
      analyser.getByteTimeDomainData(data);
      const rms = Math.sqrt(data.reduce((sum, value) => sum + Math.pow((value - 128) / 128, 2), 0) / data.length);
      volumeFramesRef.current.push(Number(Math.min(1, rms * 4).toFixed(4)));
    }, 1000);
  }

  async function startRecording() {
    if (!practice || !retention) return;
    setError("");
    setAssist(null);
    setRecordingId(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = chooseMimeType();
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      const sessionId = window.crypto.randomUUID();
      streamRef.current = stream;
      recorderRef.current = recorder;
      sessionIdRef.current = sessionId;
      chunksRef.current = [];
      sequenceRef.current = 0;
      volumeFramesRef.current = [];
      setElapsed(0);
      setIsPaused(false);
      recorder.ondataavailable = (event) => {
        if (!event.data.size) return;
        chunksRef.current.push(event.data);
        const sequence = sequenceRef.current++;
        void storeChunk(sessionId, sequence, event.data);
      };
      recorder.onstop = () => {
        const recorded = new Blob(chunksRef.current, { type: recorder.mimeType });
        const nextManifest: RecordingManifest = {
          sessionId,
          practiceId: practice.id,
          mimeType: recorder.mimeType,
          durationSeconds: elapsedRef.current,
          retainAudio: retention === "keep",
          volumeFrames: volumeFramesRef.current,
          completedAt: new Date().toISOString(),
        };
        void saveManifest(nextManifest);
        setManifest(nextManifest);
        setBlob(recorded);
        setAudioUrl(URL.createObjectURL(recorded));
        setPhase("review");
      };
      recorder.start(1000);
      beginVolumeSampling(stream);
      timerRef.current = setInterval(() => {
        if (recorder.state === "recording") setElapsed((current) => Math.min(current + 1, 600));
      }, 1000);
      setPhase("record");
    } catch {
      setPermissionState("denied");
      setError("无法开始录音。请检查麦克风权限和设备占用情况。 ");
    }
  }

  const elapsedRef = useRef(0);
  useEffect(() => {
    elapsedRef.current = elapsed;
    if (elapsed >= 600 && recorderRef.current?.state !== "inactive") stopRecording(true);
  }, [elapsed]);

  function togglePause() {
    const recorder = recorderRef.current;
    if (!recorder) return;
    if (recorder.state === "recording") {
      recorder.pause();
      setIsPaused(true);
    } else if (recorder.state === "paused") {
      recorder.resume();
      setIsPaused(false);
    }
  }

  function stopRecording(limitReached = false) {
    const recorder = recorderRef.current;
    if (!recorder || recorder.state === "inactive") return;
    if (!limitReached && !window.confirm("确认结束这次录音吗？结束后可以先回放再提交。")) return;
    recorder.stop();
    streamRef.current?.getTracks().forEach((track) => track.stop());
    if (timerRef.current) clearInterval(timerRef.current);
    if (volumeTimerRef.current) clearInterval(volumeTimerRef.current);
    void analyserContextRef.current?.close();
  }

  async function askForAssist() {
    if (!practice) return;
    setError("");
    try {
      const response = await apiFetch<Assist>(`/practices/${practice.id}/assist`, {
        method: "POST",
        body: JSON.stringify({ elapsed_seconds: elapsed }),
      });
      setAssist(response);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "暂时无法取得提示。 ");
    }
  }

  async function submitRecording() {
    if (!blob || !manifest) return;
    setError("");
    setStatusMessage("正在安全上传录音…");
    setPhase("processing");
    try {
      let nextRecordingId = recordingId;
      if (!nextRecordingId) {
        const form = new FormData();
        const extension = manifest.mimeType.includes("mp4") ? "m4a" : manifest.mimeType.includes("ogg") ? "ogg" : "webm";
        form.append("file", blob, `recording.${extension}`);
        form.append("duration_seconds", String(Math.max(1, manifest.durationSeconds)));
        form.append("retain_audio", String(manifest.retainAudio));
        form.append("metrics_json", JSON.stringify({ volumeFrames: manifest.volumeFrames }));
        const recording = await apiFetch<Recording>(`/practices/${manifest.practiceId}/recordings`, {
          method: "POST",
          body: form,
        });
        nextRecordingId = recording.id;
        setRecordingId(recording.id);
        const uploadedManifest = { ...manifest, recordingId: recording.id };
        setManifest(uploadedManifest);
        await saveManifest(uploadedManifest);
      }
      setStatusMessage("录音已上传，正在创建分析任务…");
      const job = await apiFetch<AnalysisJob>(`/recordings/${nextRecordingId}/analysis-jobs`, { method: "POST" });
      await pollJob(job.id);
    } catch (caught) {
      setPhase("review");
      setError(caught instanceof ApiError ? caught.message : "提交失败，录音仍保存在本机，可以重试。 ");
    }
  }

  async function pollJob(jobId: string) {
    for (let attempt = 0; attempt < 900; attempt += 1) {
      const job = await apiFetch<AnalysisJob>(`/analysis-jobs/${jobId}`);
      if (job.status === "completed") {
        if (!job.feedback_id) throw new ApiError("FEEDBACK_MISSING", "分析完成但反馈结果不存在。", 500);
        const result = await apiFetch<Feedback>(`/feedback/${job.feedback_id}`);
        setFeedback(result);
        if (manifest) await clearSession(manifest.sessionId);
        setBlob(null);
        setManifest(null);
        setRecordingId(null);
        setStatusMessage("分析完成，以下反馈由云端模型生成。 ");
        setPhase("done");
        return;
      }
      if (job.status === "failed") {
        if (manifest && !manifest.retainAudio) {
          const retryManifest = { ...manifest, recordingId: undefined };
          setManifest(retryManifest);
          setRecordingId(null);
          await saveManifest(retryManifest);
        }
        setStatusMessage("分析失败，但这段录音仍保存在本机，可以直接重新提交，无需重新录制。");
        setError(job.error_message ?? "分析没有完成，请重试。 ");
        setPhase("done");
        return;
      }
      setStatusMessage(job.status === "queued" ? "分析任务排队中…" : "正在转写和分析…");
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
    setError("分析时间超过 15 分钟，任务和录音仍已保存，可以直接重试。 ");
    setPhase("done");
  }

  async function discardLocalRecording() {
    if (!manifest || !window.confirm("确认删除这次练习和本机录音吗？")) return;
    try {
      if (practice) {
        await apiFetch(`/practices/${practice.id}?confirm=true`, { method: "DELETE" });
      }
      await clearSession(manifest.sessionId);
      setBlob(null);
      setManifest(null);
      setRecordingId(null);
      setAudioUrl("");
      setFeedback(null);
      setError("");
      setStatusMessage("");
      setPractice(null);
      setPhase("create");
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "删除录音失败，请重试。 ");
    }
  }

  return (
    <main className="min-h-screen px-4 py-5 sm:px-7 lg:px-10">
      {!retention && retentionReady && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="retention-title">
          <section className="modal-card">
            <span className="eyebrow">开始前的隐私选择</span>
            <h2 id="retention-title">分析完成后，是否保留原始录音？</h2>
            <p className="muted">录音只用于转写、回放和定位建议。未经单独同意，不会用于模型训练。你之后可以修改。</p>
            <div className="choice-stack">
              <button className="choice-card" onClick={() => selectRetention("delete")}>
                <strong>分析后删除原音频</strong>
                <span>云端副本处理后删除；失败时仅在本机临时缓存供重试</span>
              </button>
              <button className="choice-card" onClick={() => selectRetention("keep")}>
                <strong>保留原音频</strong>
                <span>方便回放和定位证据，可随时删除</span>
              </button>
            </div>
            <small>这里没有默认选项，需要你主动选择。</small>
          </section>
        </div>
      )}

      <header className="shell header-bar">
        <a className="brand" href="#" onClick={() => phase === "create" || setPhase("create")}>
          <span className="brand-mark">声</span>
          <span><strong>表达练习教练</strong><small>把每一遍，说得更清楚</small></span>
        </a>
        <div className="privacy-pill"><span className="dot" /> 录音由你控制</div>
      </header>

      <div className="shell progress-row" aria-label="练习进度">
        {["设定场景", "准备录音", "开始表达", "查看反馈"].map((label, index) => {
          const step = phase === "create" ? 0 : phase === "prepare" ? 1 : phase === "record" ? 2 : 3;
          return <div key={label} className={`progress-step ${index <= step ? "active" : ""}`}><span>{index + 1}</span>{label}</div>;
        })}
      </div>

      {phase === "create" && (
        <section className="shell hero-grid">
          <div className="hero-copy">
            <span className="eyebrow">一次真实练习，三条重点建议</span>
            <h1>你来表达，<em>我们帮你看清。</em></h1>
            <p>选一个真实场景，说到卡住时再要提示。结束后，每条建议都能回到你的原话。</p>
            <div className="trust-row"><span>不替你写稿</span><span>不评价人格</span><span>由你控制录音</span></div>
          </div>
          <form className="panel create-panel" onSubmit={createPractice}>
            <div className="section-heading"><span>01</span><div><h2>今天要练什么？</h2><p>先选一个最接近的场景</p></div></div>
            <div className="scenario-grid">
              {SCENARIOS.map((item) => (
                <button type="button" key={item.id} className={`scenario-card ${scenario === item.id ? "selected" : ""}`} onClick={() => setScenario(item.id)}>
                  <span className="scenario-icon">{item.icon}</span><strong>{item.name}</strong><small>{item.description}</small>
                </button>
              ))}
            </div>
            <label>用一句话描述你的具体场景<input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={120} required /></label>
            <div className="field-row">
              <label>听众是谁<input value={audience} onChange={(event) => setAudience(event.target.value)} maxLength={120} /></label>
              <label>目标时长<select value={targetMinutes} onChange={(event) => setTargetMinutes(Number(event.target.value))}>{[1, 2, 3, 5, 10].map((minute) => <option key={minute} value={minute}>{minute} 分钟</option>)}</select></label>
            </div>
            <label>这次最想达到什么目标<input value={goal} onChange={(event) => setGoal(event.target.value)} maxLength={300} /></label>
            <label>必须讲到的信息（选填）<input value={requiredPoint} onChange={(event) => setRequiredPoint(event.target.value)} maxLength={80} placeholder="例如：延期原因和需要的资源" /></label>
            {error && <div className="error-box" role="alert">{error}</div>}
            <button className="primary-button" type="submit">整理练习卡 <span>→</span></button>
          </form>
        </section>
      )}

      {phase === "prepare" && practice && (
        <section className="shell stage-layout">
          <div className="panel task-card">
            <span className="eyebrow">你的练习任务</span><h1>{practice.title}</h1>
            <dl><div><dt>听众</dt><dd>{practice.audience || "未指定"}</dd></div><div><dt>目标</dt><dd>{practice.goal || "把核心意思说清楚"}</dd></div><div><dt>时长</dt><dd>{formatTime(practice.target_duration_seconds)}</dd></div></dl>
            <div className="retention-note"><strong>原音频策略</strong><span>{retention === "keep" ? "分析后保留，可回放或删除" : "分析完成后删除，只保留结果"}</span><button onClick={() => setRetention(null)}>修改</button></div>
          </div>
          <div className="panel device-card">
            <span className="eyebrow">录音前检查</span><h2>先确认听得见你</h2><p className="muted">检测持续 10 秒，不会保存测试音频。</p>
            <div className="level-meter"><span style={{ width: `${Math.max(4, deviceLevel * 100)}%` }} /></div>
            {permissionState === "testing" && <p className="status-line"><span className="pulse" /> 正在听取音量，请说一句话…</p>}
            {permissionState === "ready" && <p className="success-line">麦克风工作正常，可以开始。</p>}
            {permissionState === "denied" && <div className="error-box">请点击地址栏左侧的权限图标，将麦克风改为“允许”，再重新检测。</div>}
            {permissionState !== "ready" ? <button className="secondary-button" onClick={testMicrophone} disabled={permissionState === "testing"}>{permissionState === "testing" ? "检测中…" : "检测麦克风"}</button> : <button className="primary-button" onClick={startRecording}>开始录音 <span>●</span></button>}
            {error && <div className="error-box" role="alert">{error}</div>}
          </div>
        </section>
      )}

      {phase === "record" && practice && (
        <section className="shell recording-shell">
          <div className="recording-top"><span className="live-badge"><i /> {isPaused ? "已暂停" : "正在录音"}</span><span>目标 {formatTime(practice.target_duration_seconds)}</span></div>
          <div className="timer">{formatTime(elapsed)}</div>
          <div className="progress-track"><span style={{ width: `${Math.min(100, (elapsed / practice.target_duration_seconds) * 100)}%` }} /></div>
          <h2>{practice.title}</h2><p>{practice.goal}</p>
          {assist && <div className="assist-card"><span>接着说可以试试</span>{assist.structure_question && <h3>{assist.structure_question}</h3>}<div>{assist.keywords.map((word) => <button key={word}>{word}</button>)}</div></div>}
          {error && <div className="error-box" role="alert">{error}</div>}
          <div className="record-controls">
            <button className="assist-button" onClick={askForAssist}>卡住了，帮我接着说</button>
            <button className="round-control" aria-label={isPaused ? "继续录音" : "暂停录音"} onClick={togglePause}>{isPaused ? "▶" : "Ⅱ"}</button>
            <button className="stop-button" onClick={() => stopRecording(false)}>结束录音</button>
          </div>
          <small>提示只在你主动点击时出现，录音默认继续。</small>
        </section>
      )}

      {phase === "review" && blob && manifest && (
        <section className="shell stage-layout review-layout">
          <div className="panel task-card"><span className="eyebrow">录音已保存在本机</span><h1>先听一遍，再决定是否提交</h1><p className="muted">时长 {formatTime(manifest.durationSeconds)} · {manifest.retainAudio ? "分析后保留原音频" : "分析后删除原音频"}</p>{audioUrl && <audio className="audio-player" controls src={audioUrl} />}{statusMessage && <div className="info-box">{statusMessage}</div>}</div>
          <div className="panel device-card"><span className="eyebrow">下一步</span><h2>生成转写与反馈</h2><p className="muted">提交后，录音会发送到 AIHubMix 及其上游模型进行转写和分析；处理可能需要数十秒。</p>{error && <div className="error-box" role="alert">{error}</div>}<button className="primary-button" onClick={submitRecording}>提交云端分析 <span>→</span></button><button className="text-button danger" onClick={discardLocalRecording}>删除这段本机录音</button></div>
        </section>
      )}

      {phase === "processing" && <section className="shell centered-state"><div className="spinner" /><h1>正在处理这次练习</h1><p>{statusMessage}</p><small>请保持页面开启；任务状态已经持久化。</small></section>}

      {phase === "done" && feedback && !error && (
        <section className="shell result-shell">
          <div className="result-heading"><span className="eyebrow">云端模型反馈</span><h1>这一遍，已经说清了什么？</h1><p>{feedback.content.summary}</p></div>
          <div className="result-grid">
            <article className="panel result-card"><h2>做得好的地方</h2>{feedback.content.strengths.map((item) => <div className="feedback-item" key={item.title}><strong>{item.title}</strong><p>{item.detail}</p>{item.evidence?.quote && <blockquote>“{item.evidence.quote}”</blockquote>}</div>)}</article>
            <article className="panel result-card"><h2>下一遍优先改进</h2>{feedback.content.improvements.map((item) => <div className="feedback-item" key={item.title}><strong>{item.title}</strong><p>{item.detail}</p>{item.evidence?.quote && <blockquote>“{item.evidence.quote}”</blockquote>}{item.action && <div className="action-note">行动：{item.action}</div>}</div>)}</article>
          </div>
          <article className="panel next-card"><span className="eyebrow">下一轮任务</span><h2>{feedback.content.next_practice}</h2><div className="dimension-row">{feedback.content.dimensions.map((item) => <span key={item.dimension}>{item.dimension} {item.level ? `${item.level}/5` : "待观察"}</span>)}</div></article>
          <details className="transcript-card"><summary>查看带时间戳转写</summary>{feedback.transcript.map((segment) => <p key={`${segment.start_seconds}-${segment.text}`}><time>{formatTime(segment.start_seconds)}</time><span>{segment.text}</span>{segment.confidence !== null && segment.confidence < 0.6 && <small>低置信度</small>}</p>)}</details>
          <p className="model-note">AIHubMix 云端分析 · {feedback.model}</p>
          <button className="secondary-button" onClick={() => { setError(""); setStatusMessage(""); setFeedback(null); setPractice(null); setPhase("create"); }}>再练一次</button>
        </section>
      )}

      {phase === "done" && (!feedback || error) && <section className="shell centered-state"><span className="state-icon">i</span><h1>云端分析未完成</h1><p>{error || statusMessage}</p><div className="boundary-note"><strong>没有生成模拟反馈</strong><span>{manifest && blob ? "录音仍在本机，可以直接重新分析，无需重新录制。" : "请根据上方错误检查云端模型与服务。"}</span></div>{manifest && blob ? <button className="primary-button" onClick={submitRecording}>重新分析这段录音</button> : <button className="secondary-button" onClick={() => { setError(""); setStatusMessage(""); setFeedback(null); setPractice(null); setPhase("create"); }}>再创建一次练习</button>}{manifest && <button className="text-button danger" onClick={discardLocalRecording}>删除录音并重新开始</button>}</section>}

      <footer className="shell footer"><span>阶段 2 · 云端分析闭环</span><span>录音和数据由你控制</span></footer>
    </main>
  );
}
