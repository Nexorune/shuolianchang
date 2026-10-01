"use client";

import { FormEvent, useEffect, useRef, useState } from "react";

import { AnalysisJob, ApiError, Assist, Feedback, LatestReport, Practice, Recording, apiFetch, apiFetchBlob } from "@/lib/api";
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
const PENDING_VIEW_KEY = "expression-coach-pending-view";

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
  const [playbackNotice, setPlaybackNotice] = useState("");
  const [manifest, setManifest] = useState<RecordingManifest | null>(null);
  const [recordingId, setRecordingId] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState("");
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [latestReport, setLatestReport] = useState<LatestReport | null>(null);
  const [focusGoal, setFocusGoal] = useState("");
  const [roundTargetSeconds, setRoundTargetSeconds] = useState<number | null>(null);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const sequenceRef = useRef(0);
  const sessionIdRef = useRef("");
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const volumeTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const volumeFramesRef = useRef<number[]>([]);
  const analyserContextRef = useRef<AudioContext | null>(null);
  const resultAudioRef = useRef<HTMLAudioElement | null>(null);
  const playbackLoadRef = useRef(0);

  useEffect(() => {
    queueMicrotask(() => {
      const stored = window.localStorage.getItem("expression-coach-retain-audio");
      if (stored === "keep" || stored === "delete") setRetention(stored);
      setRetentionReady(true);
    });
    latestManifest()
      .then(async (pending) => {
        if (!pending) {
          window.localStorage.removeItem(PENDING_VIEW_KEY);
          try {
            setLatestReport(await apiFetch<LatestReport>("/feedback/latest"));
          } catch (caught) {
            if (!(caught instanceof ApiError && caught.status === 404)) {
              setError("上次的报告暂时无法读取，请确认后端服务已启动。");
            }
          }
          return;
        }
        const [recovered, recoveredPractice] = await Promise.all([
          rebuildBlob(pending.sessionId, pending.mimeType),
          apiFetch<Practice>(`/practices/${pending.practiceId}`),
        ]);
        setPractice(recoveredPractice);
        setManifest(pending);
        setRecordingId(pending.recordingId ?? null);
        setBlob(recovered);
        setAudioUrl(URL.createObjectURL(recovered));
        setRetention(pending.retainAudio ? "keep" : "delete");
        setElapsed(pending.durationSeconds);
        setStatusMessage("发现一段尚未上传的录音，已从本机恢复。你可以继续提交。 ");
        setPhase(window.localStorage.getItem(PENDING_VIEW_KEY) === "home" ? "create" : "review");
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
    if (blob && manifest) {
      setError("请先继续处理或删除未提交录音，再开始新练习。");
      return;
    }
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
      setFocusGoal("");
      setRoundTargetSeconds(null);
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
    if (blob && manifest) {
      if (!window.confirm("重新录制会删除当前这段本机录音，确认继续吗？")) return;
      await clearSession(manifest.sessionId);
      setBlob(null);
      setManifest(null);
      setRecordingId(null);
      setAudioUrl("");
      setStatusMessage("");
    }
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
        window.localStorage.setItem(PENDING_VIEW_KEY, "review");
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
        if (manifest) {
          setLatestReport({
            feedback_id: result.id,
            practice_id: manifest.practiceId,
            duration_seconds: manifest.durationSeconds,
          });
        }
        if (manifest) await clearSession(manifest.sessionId);
        window.localStorage.removeItem(PENDING_VIEW_KEY);
        playbackLoadRef.current += 1;
        setPlaybackNotice(manifest?.retainAudio
          ? "录音已按你的选择保留，可以在报告中回听。"
          : "本次仅在当前页面可回听；刷新或离开后，原录音无法恢复。");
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
    if (!manifest || !window.confirm("确认删除这段录音并放弃本次练习吗？删除后无法恢复。")) return;
    try {
      if (practice) {
        await apiFetch(`/practices/${practice.id}?confirm=true`, { method: "DELETE" });
      }
      await clearSession(manifest.sessionId);
      window.localStorage.removeItem(PENDING_VIEW_KEY);
      setBlob(null);
      setManifest(null);
      setRecordingId(null);
      setAudioUrl("");
      playbackLoadRef.current += 1;
      setPlaybackNotice("");
      setFeedback(null);
      setError("");
      setStatusMessage("");
      setPractice(null);
      setFocusGoal("");
      setRoundTargetSeconds(null);
      setPhase("create");
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "删除录音失败，请重试。 ");
    }
  }

  function startFocusedRetry() {
    if (!feedback || !practice) return;
    const priority = feedback.content.improvements[0];
    setFocusGoal(priority?.action || feedback.content.next_practice || "把最重要的观点说得更清楚");
    setRoundTargetSeconds(60);
    setFeedback(null);
    setError("");
    setStatusMessage("");
    setElapsed(0);
    setAssist(null);
    playbackLoadRef.current += 1;
    setAudioUrl("");
    setPlaybackNotice("");
    setPhase("prepare");
  }

  function startNewPractice() {
    if (!blob || !manifest) window.localStorage.removeItem(PENDING_VIEW_KEY);
    setFeedback(null);
    setError("");
    setStatusMessage("");
    setPractice(null);
    setFocusGoal("");
    setRoundTargetSeconds(null);
    playbackLoadRef.current += 1;
    setAudioUrl("");
    setPlaybackNotice("");
    setPhase("create");
  }

  function returnToHome() {
    if (phase === "done" && feedback) {
      startNewPractice();
      return;
    }
    setError("");
    if (blob && manifest) window.localStorage.setItem(PENDING_VIEW_KEY, "home");
    setPhase("create");
  }

  function continuePendingRecording() {
    if (!blob || !manifest) return;
    setError("");
    window.localStorage.setItem(PENDING_VIEW_KEY, "review");
    setPhase("review");
  }

  async function goBack() {
    if (phase === "prepare") {
      setError("");
      setPhase(blob && manifest ? "review" : "create");
      return;
    }

    if (phase === "record") {
      if (!window.confirm("返回录音准备会删除这次尚未完成的录音，确认返回吗？")) return;
      const recorder = recorderRef.current;
      if (recorder && recorder.state !== "inactive") {
        recorder.onstop = null;
        recorder.stop();
      }
      streamRef.current?.getTracks().forEach((track) => track.stop());
      if (timerRef.current) clearInterval(timerRef.current);
      if (volumeTimerRef.current) clearInterval(volumeTimerRef.current);
      void analyserContextRef.current?.close();
      if (sessionIdRef.current) await clearSession(sessionIdRef.current);
      recorderRef.current = null;
      streamRef.current = null;
      chunksRef.current = [];
      sessionIdRef.current = "";
      setElapsed(0);
      setIsPaused(false);
      setAssist(null);
      setError("");
      setPhase("prepare");
      return;
    }

    if (phase === "review") {
      returnToHome();
      return;
    }

    if (phase === "done") returnToHome();
  }

  async function openLatestReport() {
    if (blob && manifest) {
      setError("请先处理未提交录音，再查看历史报告。");
      return;
    }
    if (!latestReport) return;
    const playbackLoad = ++playbackLoadRef.current;
    setError("");
    setAudioUrl("");
    setPlaybackNotice("正在取回原录音…");
    try {
      const [savedFeedback, savedPractice] = await Promise.all([
        apiFetch<Feedback>(`/feedback/${latestReport.feedback_id}`),
        apiFetch<Practice>(`/practices/${latestReport.practice_id}`),
      ]);
      setFeedback(savedFeedback);
      setPractice(savedPractice);
      setElapsed(latestReport.duration_seconds);
      setPhase("done");
      try {
        const job = await apiFetch<AnalysisJob>(`/analysis-jobs/${savedFeedback.analysis_job_id}`);
        const savedAudio = await apiFetchBlob(`/recordings/${job.recording_id}/audio`);
        if (playbackLoad !== playbackLoadRef.current) return;
        setAudioUrl(URL.createObjectURL(savedAudio));
        setPlaybackNotice("录音已按你的选择保留，可以在报告中回听。");
      } catch (caught) {
        if (playbackLoad !== playbackLoadRef.current) return;
        setPlaybackNotice(caught instanceof ApiError && caught.code === "AUDIO_NOT_RETAINED"
          ? "这段录音当时选择不保留，分析后已删除；仍可查看转写和建议。"
          : "原录音暂时无法读取；转写和建议仍可查看。");
      }
    } catch (caught) {
      setPlaybackNotice("");
      setError(caught instanceof ApiError ? caught.message : "读取上次报告失败，请重试。");
    }
  }

  function playFrom(seconds: number) {
    const player = resultAudioRef.current;
    if (!player) return;
    player.currentTime = seconds;
    void player.play().catch(() => setPlaybackNotice("请点击下方播放器继续回听。"));
  }

  const targetDuration = roundTargetSeconds ?? practice?.target_duration_seconds ?? targetMinutes * 60;
  const activeGoal = focusGoal || practice?.goal || goal;
  const processingStep = statusMessage.includes("正在安全上传")
    ? 0
    : statusMessage.includes("创建") || statusMessage.includes("排队") || statusMessage.includes("转写") || statusMessage.includes("分析")
      ? 1
      : 0;
  const priorityImprovement = feedback?.content.improvements[0] ?? null;
  const priorityEvidenceSeconds = priorityImprovement?.evidence?.start_seconds;
  const secondaryImprovements = feedback?.content.improvements.slice(1) ?? [];
  const hasPendingRecording = Boolean(blob && manifest);
  const backLabel = phase === "prepare"
    ? blob && manifest ? "返回录音确认" : "返回修改场景"
    : phase === "record"
      ? "返回录音准备"
      : phase === "review"
        ? "返回首页"
        : phase === "done"
          ? "返回首页"
          : null;

  return (
    <main className={`app-root phase-${phase}`}>
      {!retention && retentionReady && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="retention-title">
          <section className="modal-card">
            <div className="modal-icon" aria-hidden="true">✓</div>
            <span className="eyebrow">你的录音，你决定</span>
            <h2 id="retention-title">分析完成后，要保留原始录音吗？</h2>
            <p className="muted">录音只用于转写、回放和定位建议。未经单独同意，不会用于模型训练。你之后可以修改。</p>
            <div className="choice-stack">
      <button className="choice-card" onClick={() => selectRetention("delete")}>
                <span className="choice-radio" aria-hidden="true" /><strong>分析后删除原音频</strong>
                <span>分析后不留存；当前报告页可临时回听，离开后不可恢复</span>
              </button>
              <button className="choice-card" onClick={() => selectRetention("keep")}>
                <span className="choice-radio" aria-hidden="true" /><strong>保留原音频</strong>
                <span>方便回放和定位证据，可随时删除</span>
              </button>
            </div>
            <small>这里没有默认选项，需要你主动选择。</small>
          </section>
        </div>
      )}

      <header className="shell header-bar">
        <div className="header-main">
          {backLabel && <button type="button" className="back-button" onClick={goBack} aria-label={backLabel}><i aria-hidden="true">←</i><span>{backLabel}</span></button>}
          <div className="brand" aria-label="说练场智能表达陪练">
            <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
            <span><strong>说练场</strong><small>智能表达陪练</small></span>
          </div>
        </div>
        <div className="header-actions">
          <span className="privacy-pill"><span className="dot" /> 录音由你控制</span>
          {phase === "done" && feedback && <button className="header-button" onClick={startNewPractice}>新建练习</button>}
        </div>
      </header>

      <nav className="shell progress-row" aria-label="练习进度">
        {["设定场景", "准备录音", "开始表达", "查看反馈"].map((label, index) => {
          const step = phase === "create" ? hasPendingRecording ? 3 : 0 : phase === "prepare" ? 1 : phase === "record" ? 2 : 3;
          return <div key={label} className={`progress-step ${index < step ? "complete" : ""} ${index === step ? "active" : ""}`}><span>{index < step ? "✓" : index + 1}</span><strong>{label}</strong></div>;
        })}
      </nav>

      {phase === "create" && hasPendingRecording && manifest && (
        <section className="shell pending-recording" aria-labelledby="pending-recording-title">
          <div className="pending-recording-icon" aria-hidden="true">▶</div>
          <div>
            <span className="eyebrow">未提交录音</span>
            <h2 id="pending-recording-title">你有一段录音还没有分析</h2>
            <p>已安全保存在本机 · 时长 {formatTime(manifest.durationSeconds)}。可以继续回听、提交分析，或者明确删除。</p>
          </div>
          <div className="pending-recording-actions">
            <button type="button" className="secondary-button" onClick={continuePendingRecording}>继续处理这段录音</button>
            <button type="button" className="text-button danger" onClick={discardLocalRecording}>删除录音并放弃练习</button>
          </div>
        </section>
      )}

      {phase === "create" && (
        <section className="shell hero-grid" aria-labelledby="create-title">
          <div className="hero-copy">
            <span className="product-badge"><i /> 你的智能表达陪练</span>
            <h1 id="create-title">练一遍，<br />下一遍更清楚。</h1>
            <p>选择一个真实场景，开口说完。智能教练会从你的原话里找证据，只给最值得先改的一件事。</p>
            <div className="how-it-works" aria-label="使用步骤">
              <div><span>01</span><strong>选场景</strong><small>30 秒完成设定</small></div>
              <div><span>02</span><strong>开口说</strong><small>卡住再要提示</small></div>
              <div><span>03</span><strong>照证据改</strong><small>聚焦重练 60 秒</small></div>
            </div>
            {latestReport && !hasPendingRecording && <button type="button" className="secondary-button last-report-button" onClick={openLatestReport}>查看上次练习报告 <span aria-hidden="true">→</span></button>}
          </div>
          <form className="panel create-panel" onSubmit={createPractice}>
            <div className="section-heading"><div><span className="eyebrow">开始一次练习</span><h2>你今天要练什么？</h2><p>选一个场景，细节可以继续修改</p></div><span className="time-chip">约 3 分钟</span></div>
            <div className="scenario-grid">
              {SCENARIOS.map((item) => (
                <button type="button" key={item.id} aria-pressed={scenario === item.id} className={`scenario-card scenario-${item.id} ${scenario === item.id ? "selected" : ""}`} onClick={() => setScenario(item.id)}>
                  <span className="scenario-icon">{item.icon}</span><span><strong>{item.name}</strong><small>{item.description}</small></span><i aria-hidden="true">✓</i>
                </button>
              ))}
            </div>
            <label>具体场景<input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={120} required placeholder="例如：明天向领导汇报项目进展" /></label>
            <div className="field-row">
              <label>听众是谁<input value={audience} onChange={(event) => setAudience(event.target.value)} maxLength={120} /></label>
              <label>目标时长<select value={targetMinutes} onChange={(event) => setTargetMinutes(Number(event.target.value))}>{[1, 2, 3, 5, 10].map((minute) => <option key={minute} value={minute}>{minute} 分钟</option>)}</select></label>
            </div>
            <label>这次最想练好什么<input value={goal} onChange={(event) => setGoal(event.target.value)} maxLength={300} /></label>
            <label>必须讲到的信息 <small>选填</small><input value={requiredPoint} onChange={(event) => setRequiredPoint(event.target.value)} maxLength={80} placeholder="例如：延期原因和需要的资源" /></label>
            {error && <div className="error-box" role="alert">{error}</div>}
            <button className="primary-button" type="submit" disabled={hasPendingRecording}><span>{hasPendingRecording ? "请先处理未提交录音" : "准备开始练习"}</span><i aria-hidden="true">→</i></button>
            <p className="form-footnote"><span className="dot" /> {hasPendingRecording ? "处理完上方录音后，才能开始新练习" : "录音先保存在本机，提交前由你确认"}</p>
          </form>
        </section>
      )}

      {phase === "prepare" && practice && (
        <section className="shell stage-layout" aria-labelledby="prepare-title">
          <div className="panel task-card">
            <span className="eyebrow">本轮练习卡</span><h1 id="prepare-title">{practice.title}</h1>
            {focusGoal && <div className="focus-banner"><span>聚焦重练</span><strong>{focusGoal}</strong></div>}
            <dl><div><dt>听众</dt><dd>{practice.audience || "未指定"}</dd></div><div><dt>本轮目标</dt><dd>{activeGoal || "把核心意思说清楚"}</dd></div><div><dt>建议时长</dt><dd>{formatTime(targetDuration)}</dd></div></dl>
            <div className="retention-note"><strong>原音频策略</strong><span>{retention === "keep" ? "分析后保留，可回放或删除" : "分析后不留存，当前报告页可临时回听"}</span><button onClick={() => setRetention(null)}>修改</button></div>
          </div>
          <div className="panel device-card">
            <div className="device-visual" aria-hidden="true"><span>●</span><i /><i /><i /><i /><i /></div>
            <span className="eyebrow">录音前检查</span><h2>先确认听得见你</h2><p className="muted">检测最多持续 10 秒，不会保存这段测试音频。</p>
            <div className="level-meter"><span style={{ width: `${Math.max(4, deviceLevel * 100)}%` }} /></div>
            {permissionState === "testing" && <p className="status-line"><span className="pulse" /> 正在听取音量，请说一句话…</p>}
            {permissionState === "ready" && <p className="success-line">✓ 麦克风工作正常，可以开始。</p>}
            {permissionState === "denied" && <div className="error-box">请点击地址栏左侧的权限图标，将麦克风改为“允许”，再重新检测。</div>}
            {blob && manifest && <div className="info-box"><strong>原录音仍安全保存在本机</strong><br />点击返回可继续回听或提交；重新录制前会再向你确认。</div>}
            {permissionState !== "ready" ? <button className="secondary-button" onClick={testMicrophone} disabled={permissionState === "testing"}>{permissionState === "testing" ? "检测中…" : "检测麦克风"}</button> : <button className="primary-button" onClick={startRecording}><span>{blob && manifest ? "重新录制" : "开始录音"}</span><i aria-hidden="true">●</i></button>}
            {error && <div className="error-box" role="alert">{error}</div>}
          </div>
        </section>
      )}

      {phase === "record" && practice && (
        <section className="shell recording-shell" aria-labelledby="recording-title">
          <div className="recording-top"><span className={`live-badge ${isPaused ? "paused" : ""}`}><i /> {isPaused ? "录音已暂停" : "正在录音"}</span><span className="target-chip">目标 {formatTime(targetDuration)}</span></div>
          <div className="timer">{formatTime(elapsed)}</div>
          <div className="voice-bars" aria-hidden="true">{[24, 45, 68, 38, 76, 52, 30, 64, 82, 44, 58, 28, 70, 48, 34].map((height, index) => <i key={index} style={{ height: `${isPaused ? 10 : height}%` }} />)}</div>
          <div className="progress-track"><span style={{ width: `${Math.min(100, (elapsed / targetDuration) * 100)}%` }} /></div>
          <div className="recording-task"><span>当前任务</span><h2 id="recording-title">{practice.title}</h2><p>{activeGoal}</p></div>
          {assist && <div className="assist-card">
            <span>接着说，可以从这里继续</span>
            {assist.structure_question && <h3>{assist.structure_question}</h3>}
            <div className="assist-keywords">{assist.keywords.map((word) => <span key={word}>{word}</span>)}</div>
            {assist.example_sentence && <div className="assist-example"><strong>参考说法 · 请换成你的真实信息</strong><p>{assist.example_sentence}</p></div>}
          </div>}
          {error && <div className="error-box" role="alert">{error}</div>}
          <div className="record-controls">
            <button className="assist-button" onClick={askForAssist}><span aria-hidden="true">✦</span> 卡住了，帮我接着说</button>
            <button className="round-control" aria-label={isPaused ? "继续录音" : "暂停录音"} onClick={togglePause}>{isPaused ? "▶" : "Ⅱ"}</button>
            <button className="stop-button" onClick={() => stopRecording(false)}><i aria-hidden="true" />结束录音</button>
          </div>
          <small>提示只在你主动点击时出现，录音默认继续。</small>
        </section>
      )}

      {phase === "review" && blob && manifest && (
        <section className="shell stage-layout review-layout">
          <div className="panel task-card"><span className="status-badge success">✓ 录音已安全保存在本机</span><h1>先听一遍，再决定是否提交</h1><p className="muted">时长 {formatTime(manifest.durationSeconds)} · {manifest.retainAudio ? "分析后保留原音频" : "分析后不留存，当前报告页可临时回听"}</p>{audioUrl && <audio className="audio-player" controls src={audioUrl} />}{statusMessage && <div className="info-box">{statusMessage}</div>}</div>
          <div className="panel device-card"><span className="eyebrow">下一步</span><h2>生成转写与反馈</h2><p className="muted">提交后，录音会发送到 AIHubMix 及其上游模型进行转写和分析，通常需要数十秒。</p><div className="data-note"><strong>会发送</strong><span>本次录音、任务目标和必要的分析指令</span></div>{error && <div className="error-box" role="alert">{error}</div>}<button className="primary-button" onClick={submitRecording}><span>提交云端分析</span><i aria-hidden="true">→</i></button><button className="text-button danger" onClick={discardLocalRecording}>删除录音并放弃练习</button></div>
        </section>
      )}

      {phase === "processing" && <section className="shell processing-layout" aria-live="polite"><div className="processing-orbit" aria-hidden="true"><span /><i /><i /></div><span className="eyebrow">云端分析中</span><h1>正在认真听你刚才说的话</h1><p>{statusMessage}</p><div className="processing-steps">{["安全上传录音", "语音转写与表达分析", "整理证据与建议"].map((label, index) => <div key={label} className={index < processingStep ? "complete" : index === processingStep ? "active" : "pending"}><span>{index < processingStep ? "✓" : index + 1}</span><strong>{label}</strong><small>{index < processingStep ? "已完成" : index === processingStep ? "正在进行" : "等待中"}</small></div>)}</div><small>任务状态已保存。暂时不要关闭页面，失败后仍可直接重试这段录音。</small></section>}

      {phase === "done" && feedback && !error && (
        <section className="shell result-shell" aria-labelledby="result-title">
          <div className="result-heading"><span className="status-badge success">✓ 分析完成</span><p className="result-kicker">本次练习报告</p><h1 id="result-title">这一遍，你已经把核心意思说出来了。</h1><p>{feedback.content.summary}</p><div className="result-meta"><span>{formatTime(elapsed)} 练习时长</span><span>{feedback.transcript.length} 个转写片段</span><span>证据化反馈</span></div></div>
          <article className="panel result-playback"><div><span className="eyebrow">先听原话，再看建议</span><h2>回听这次练习</h2><p>{playbackNotice || "这段录音暂时无法回听，仍可查看转写和建议。"}</p></div>{audioUrl && <audio ref={resultAudioRef} className="audio-player" controls preload="metadata" src={audioUrl} aria-label="回听本次练习录音" onError={() => setPlaybackNotice("原录音暂时无法播放；转写和建议仍可查看。")}/>}</article>
          <div className="result-report-grid">
            <article className="priority-card">
              <div className="priority-label"><span>01</span><strong>下一遍，先改这一件事</strong></div>
              <h2>{priorityImprovement?.title || "围绕核心观点再练一遍"}</h2>
              <p>{priorityImprovement?.detail || feedback.content.next_practice}</p>
              {priorityImprovement?.evidence?.quote && <blockquote><span>你的原话{priorityEvidenceSeconds != null ? ` · ${formatTime(priorityEvidenceSeconds)}` : ""}</span>“{priorityImprovement.evidence.quote}”{audioUrl && priorityEvidenceSeconds != null && <button type="button" className="evidence-play" onClick={() => playFrom(priorityEvidenceSeconds)}>播放这一处</button>}</blockquote>}
              {priorityImprovement?.action && <div className="action-note"><span>下一遍这样做</span><strong>{priorityImprovement.action}</strong></div>}
              <button className="primary-button retry-button" onClick={startFocusedRetry}><span>针对这一条再练 60 秒</span><i aria-hidden="true">→</i></button>
            </article>
            <aside className="result-side">
              <article className="panel result-card strengths-card"><div className="card-title"><span>✓</span><h2>已经做得不错</h2></div>{feedback.content.strengths.map((item) => <div className="feedback-item" key={item.title}><strong>{item.title}</strong><p>{item.detail}</p>{item.evidence?.quote && <blockquote>“{item.evidence.quote}”</blockquote>}</div>)}</article>
              <article className="panel result-card dimensions-card"><h2>本次观察维度</h2><div className="dimension-list">{feedback.content.dimensions.map((item) => <div key={item.dimension}><span>{item.dimension}</span><strong>{item.level ? `${item.level}/5` : "待观察"}</strong><small>{item.note}</small></div>)}</div></article>
            </aside>
          </div>
          {secondaryImprovements.length > 0 && <article className="panel secondary-feedback"><div><span className="eyebrow">等下一轮再关注</span><h2>其他可改进点</h2></div>{secondaryImprovements.map((item) => <div className="feedback-item" key={item.title}><strong>{item.title}</strong><p>{item.detail}</p>{item.evidence?.quote && <blockquote>“{item.evidence.quote}”</blockquote>}</div>)}</article>}
          <article className="panel next-card"><div><span className="eyebrow">教练给你的下一轮任务</span><h2>{feedback.content.next_practice}</h2></div><button className="secondary-button" onClick={startFocusedRetry}>按这个任务再练</button></article>
          <details className="transcript-card"><summary>查看带时间戳转写</summary>{feedback.transcript.map((segment) => <p key={`${segment.start_seconds}-${segment.text}`}>{audioUrl ? <button type="button" className="transcript-time" onClick={() => playFrom(segment.start_seconds)} aria-label={`从 ${formatTime(segment.start_seconds)} 回听`}>{formatTime(segment.start_seconds)}</button> : <time>{formatTime(segment.start_seconds)}</time>}<span>{segment.text}</span>{segment.confidence !== null && segment.confidence < 0.6 && <small>低置信度</small>}</p>)}</details>
          <div className="result-footer"><p className="model-note">{feedback.provider === "aihubmix" ? "AIHubMix 云端分析" : "分析服务"} · {feedback.model} · 建议仅基于本次录音</p><button className="text-button" onClick={startNewPractice}>创建一个新练习</button></div>
        </section>
      )}

      {phase === "done" && (!feedback || error) && <section className="shell centered-state error-state"><span className="state-icon">!</span><span className="eyebrow">你的录音没有丢失</span><h1>云端分析没有完成</h1><p>{error || statusMessage}</p><div className="boundary-note"><strong>没有用模拟内容代替结果</strong><span>{manifest && blob ? "录音仍安全保存在本机，可以直接重新分析，不需要再录一遍。" : "请稍后重试；如果持续失败，请联系服务维护人员。"}</span></div>{manifest && blob ? <button className="primary-button compact-button" onClick={submitRecording}><span>重新分析这段录音</span><i aria-hidden="true">→</i></button> : <button className="secondary-button" onClick={startNewPractice}>再创建一次练习</button>}{manifest && <button className="text-button danger" onClick={discardLocalRecording}>删除录音并放弃练习</button>}</section>}

      <footer className="shell footer"><span>说练场 · 网页版</span><span>录音和数据由你控制</span></footer>
    </main>
  );
}
