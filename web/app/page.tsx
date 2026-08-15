"use client";

import {
  Activity,
  AlertTriangle,
  AudioLines,
  Check,
  Cpu,
  Database,
  Headphones,
  KeyRound,
  Loader2,
  MessageSquareText,
  Mic,
  PanelRight,
  Play,
  Plus,
  RefreshCw,
  Send,
  ShieldCheck,
  Square,
  Terminal,
  Trash2,
  Volume2,
  VolumeX,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import {
  FormEvent,
  KeyboardEvent,
  MutableRefObject,
  useEffect,
  useRef,
  useState,
} from "react";

const API_BASE = "http://127.0.0.1:7040";
const TOKEN_STORAGE_KEY = "project-jarvis.web-token";
const MODE_STORAGE_KEY = "project-jarvis.mode";
const MAX_RECORDING_MS = 60_000;
const TARGET_SAMPLE_RATE = 16_000;

type Mode = "text" | "voice" | "hybrid";
type JarvisState = "idle" | "listening" | "thinking" | "speaking" | "error";
type ErrorArea = "connection" | "chat" | "stt" | "tts" | "session";

type ServiceStatus = Record<string, { ready: boolean }>;

type ModelOption = {
  name: string;
  selected: boolean;
};

type CommandApproval = {
  approvalId: string;
  command: string;
  expiresAt: number;
  status: "pending" | "executing" | "executed" | "dismissed" | "expired" | "failed";
  output?: string;
};

type ChatMessage = {
  id: string;
  role: "user" | "assistant" | "tool";
  text: string;
  createdAt: number;
  streaming?: boolean;
  route?: string;
  approvals?: CommandApproval[];
};

type AppError = {
  code: string;
  message: string;
  area: ErrorArea;
};

type SseEvent = {
  event: string;
  data: Record<string, unknown>;
};

type RecordingSession = {
  stream: MediaStream;
  context: AudioContext;
  source: MediaStreamAudioSourceNode;
  analyser: AnalyserNode;
  processor: ScriptProcessorNode;
  sink: GainNode;
  chunks: Float32Array[];
  frameId: number;
  timeoutId: number;
  sampleRate: number;
};

class JarvisApiError extends Error {
  code: string;
  status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.name = "JarvisApiError";
    this.code = code;
    this.status = status;
  }
}

function isAbortError(error: unknown) {
  return (
    typeof error === "object" &&
    error !== null &&
    "name" in error &&
    error.name === "AbortError"
  );
}

const SERVICE_META: Record<string, { label: string; icon: LucideIcon }> = {
  ollama: { label: "Ollama", icon: Cpu },
  memory: { label: "Memory", icon: Database },
  stt: { label: "Speech input", icon: Mic },
  tts: { label: "Voice engine", icon: Headphones },
  applio: { label: "Voice conversion", icon: AudioLines },
};

const MODE_OPTIONS: Array<{ value: Mode; label: string; icon: LucideIcon }> = [
  { value: "text", label: "Text", icon: MessageSquareText },
  { value: "voice", label: "Voice", icon: Mic },
  { value: "hybrid", label: "Hybrid", icon: AudioLines },
];

function makeId(prefix: string) {
  const suffix =
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `${prefix}-${suffix}`;
}

function formatClock(timestamp: number) {
  return new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
  }).format(timestamp);
}

function modelLabel(name: string) {
  const [family, size] = name.split(":", 2);
  const readable = family
    .split("-")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
  return size ? `${readable} · ${size}` : readable;
}

async function parseApiError(response: Response) {
  try {
    const payload = (await response.json()) as {
      error?: { code?: string; message?: string };
    };
    return new JarvisApiError(
      payload.error?.code ?? "request_failed",
      payload.error?.message ?? `The local companion returned ${response.status}.`,
      response.status,
    );
  } catch {
    return new JarvisApiError(
      "request_failed",
      `The local companion returned ${response.status}.`,
      response.status,
    );
  }
}

async function jarvisFetch(
  path: string,
  token: string,
  init: RequestInit = {},
) {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers,
      cache: "no-store",
    });
  } catch (error) {
    if (isAbortError(error)) throw error;
    throw new JarvisApiError(
      "companion_unreachable",
      "The local Jarvis companion could not be reached.",
      0,
    );
  }

  if (!response.ok) throw await parseApiError(response);
  return response;
}

async function readJson<T>(
  path: string,
  token: string,
  init: RequestInit = {},
) {
  const response = await jarvisFetch(path, token, init);
  return (await response.json()) as T;
}

async function consumeSse(
  response: Response,
  onEvent: (event: SseEvent) => void | Promise<void>,
) {
  if (!response.body) {
    throw new JarvisApiError(
      "stream_unavailable",
      "The response stream was unavailable.",
      response.status,
    );
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const processBlock = async (block: string) => {
    let event = "message";
    const dataLines: string[] = [];

    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
    }

    if (!dataLines.length) return;

    try {
      const data = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
      await onEvent({ event, data });
    } catch (error) {
      if (error instanceof SyntaxError) {
        throw new JarvisApiError(
          "invalid_stream",
          "Jarvis returned an invalid response event.",
          response.status,
        );
      }
      throw error;
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, "\n");

    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary).trim();
      buffer = buffer.slice(boundary + 2);
      if (block) await processBlock(block);
      boundary = buffer.indexOf("\n\n");
    }

    if (done) break;
  }

  if (buffer.trim()) await processBlock(buffer.trim());
}

function joinAudioChunks(chunks: Float32Array[]) {
  const length = chunks.reduce((total, chunk) => total + chunk.length, 0);
  const joined = new Float32Array(length);
  let offset = 0;
  for (const chunk of chunks) {
    joined.set(chunk, offset);
    offset += chunk.length;
  }
  return joined;
}

function downsample(input: Float32Array, sourceRate: number, targetRate: number) {
  if (sourceRate === targetRate) return input;
  if (sourceRate < targetRate) {
    throw new Error("The browser audio sample rate is unsupported.");
  }

  const ratio = sourceRate / targetRate;
  const output = new Float32Array(Math.round(input.length / ratio));
  let outputIndex = 0;
  let inputIndex = 0;

  while (outputIndex < output.length) {
    const nextInputIndex = Math.round((outputIndex + 1) * ratio);
    let total = 0;
    let count = 0;
    for (let index = inputIndex; index < nextInputIndex && index < input.length; index += 1) {
      total += input[index];
      count += 1;
    }
    output[outputIndex] = count ? total / count : 0;
    outputIndex += 1;
    inputIndex = nextInputIndex;
  }

  return output;
}

function encodeWav(samples: Float32Array, sampleRate = TARGET_SAMPLE_RATE) {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);

  const writeText = (offset: number, value: string) => {
    for (let index = 0; index < value.length; index += 1) {
      view.setUint8(offset + index, value.charCodeAt(index));
    }
  };

  writeText(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeText(8, "WAVE");
  writeText(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeText(36, "data");
  view.setUint32(40, samples.length * 2, true);

  let offset = 44;
  for (const sample of samples) {
    const clamped = Math.max(-1, Math.min(1, sample));
    view.setInt16(
      offset,
      clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff,
      true,
    );
    offset += 2;
  }

  return new Blob([buffer], { type: "audio/wav" });
}

function splitSpeech(text: string) {
  const normalized = text.replace(/\s+/g, " ").trim();
  if (!normalized) return [];

  const chunks: string[] = [];
  let current = "";
  const parts = normalized.match(/[^.!?]+[.!?]+|[^.!?]+$/g) ?? [normalized];

  const flushWords = (value: string) => {
    let wordChunk = "";
    for (const word of value.split(" ")) {
      if (`${wordChunk} ${word}`.trim().length > 900) {
        if (wordChunk) chunks.push(wordChunk);
        wordChunk = word;
      } else {
        wordChunk = `${wordChunk} ${word}`.trim();
      }
    }
    if (wordChunk) chunks.push(wordChunk);
  };

  for (const part of parts) {
    const candidate = `${current} ${part.trim()}`.trim();
    if (candidate.length <= 900) {
      current = candidate;
      continue;
    }
    if (current) chunks.push(current);
    current = "";
    if (part.trim().length > 900) flushWords(part.trim());
    else current = part.trim();
  }
  if (current) chunks.push(current);
  return chunks;
}

function appendSentence(current: string, next: string) {
  const clean = next.trim();
  if (!clean) return current;
  return current ? `${current} ${clean}` : clean;
}

function stateLabel(state: JarvisState) {
  return {
    idle: "Ready",
    listening: "Listening",
    thinking: "Thinking",
    speaking: "Speaking",
    error: "Attention",
  }[state];
}

function AmbientField({
  state,
  reducedMotion,
}: {
  state: JarvisState;
  reducedMotion: boolean;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;

    const colors: Record<JarvisState, string> = {
      idle: "112, 135, 148",
      listening: "69, 221, 255",
      thinking: "231, 177, 78",
      speaking: "103, 238, 209",
      error: "245, 100, 100",
    };
    const particles: Array<{
      x: number;
      y: number;
      vx: number;
      vy: number;
      radius: number;
      alpha: number;
    }> = [];
    let width = 0;
    let height = 0;
    let frameId = 0;

    const resize = () => {
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = width * ratio;
      canvas.height = height * ratio;
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      particles.length = 0;
      const count = Math.min(78, Math.max(28, Math.round(width / 25)));
      for (let index = 0; index < count; index += 1) {
        particles.push({
          x: Math.random() * width,
          y: Math.random() * height,
          vx: (Math.random() - 0.5) * 0.11,
          vy: (Math.random() - 0.5) * 0.11,
          radius: Math.random() * 1.15 + 0.35,
          alpha: Math.random() * 0.35 + 0.12,
        });
      }
    };

    const draw = () => {
      context.clearRect(0, 0, width, height);
      context.lineWidth = 0.5;
      context.strokeStyle = "rgba(92, 112, 123, 0.08)";
      for (let x = 24; x < width; x += 96) {
        context.beginPath();
        context.moveTo(x, 0);
        context.lineTo(x, height);
        context.stroke();
      }
      for (let y = 24; y < height; y += 96) {
        context.beginPath();
        context.moveTo(0, y);
        context.lineTo(width, y);
        context.stroke();
      }

      for (let index = 0; index < particles.length; index += 1) {
        const particle = particles[index];
        if (!reducedMotion) {
          particle.x += particle.vx;
          particle.y += particle.vy;
          if (particle.x < -4) particle.x = width + 4;
          if (particle.x > width + 4) particle.x = -4;
          if (particle.y < -4) particle.y = height + 4;
          if (particle.y > height + 4) particle.y = -4;
        }

        context.fillStyle = `rgba(${colors[state]}, ${particle.alpha})`;
        context.beginPath();
        context.arc(particle.x, particle.y, particle.radius, 0, Math.PI * 2);
        context.fill();

        for (let otherIndex = index + 1; otherIndex < particles.length; otherIndex += 1) {
          const other = particles[otherIndex];
          const dx = particle.x - other.x;
          const dy = particle.y - other.y;
          const distance = Math.sqrt(dx * dx + dy * dy);
          if (distance < 92) {
            context.strokeStyle = `rgba(${colors[state]}, ${0.04 * (1 - distance / 92)})`;
            context.beginPath();
            context.moveTo(particle.x, particle.y);
            context.lineTo(other.x, other.y);
            context.stroke();
          }
        }
      }

      if (!reducedMotion) frameId = window.requestAnimationFrame(draw);
    };

    const handleResize = () => {
      resize();
      if (reducedMotion) draw();
    };

    resize();
    draw();
    window.addEventListener("resize", handleResize);
    return () => {
      window.removeEventListener("resize", handleResize);
      window.cancelAnimationFrame(frameId);
    };
  }, [reducedMotion, state]);

  return <canvas ref={canvasRef} className="ambient-field" aria-hidden="true" />;
}

function CoreVisualizer({
  state,
  mode,
  activityRef,
  reducedMotion,
  disabled,
  onToggleListening,
}: {
  state: JarvisState;
  mode: Mode;
  activityRef: MutableRefObject<number>;
  reducedMotion: boolean;
  disabled: boolean;
  onToggleListening: () => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    let frameId = 0;
    let phase = 0;
    let size = 0;

    const color: Record<JarvisState, string> = {
      idle: "#79dff2",
      listening: "#4ee7ff",
      thinking: "#e8b24f",
      speaking: "#69efd1",
      error: "#f16464",
    };

    const resize = () => {
      const bounds = canvas.getBoundingClientRect();
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      size = Math.min(bounds.width, bounds.height);
      canvas.width = bounds.width * ratio;
      canvas.height = bounds.height * ratio;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
    };

    const draw = () => {
      const bounds = canvas.getBoundingClientRect();
      const centerX = bounds.width / 2;
      const centerY = bounds.height / 2;
      const baseRadius = size * 0.245;
      context.clearRect(0, 0, bounds.width, bounds.height);

      const liveActivity = activityRef.current;
      const synthetic =
        state === "thinking"
          ? 0.2 + Math.abs(Math.sin(phase * 1.8)) * 0.32
          : state === "speaking"
            ? 0.28 + Math.abs(Math.sin(phase * 3.3) * Math.cos(phase * 1.4)) * 0.5
            : state === "idle"
              ? 0.08
              : state === "error"
                ? 0.14
                : liveActivity;
      const activity = Math.max(0.05, Math.min(1, synthetic));

      context.save();
      context.translate(centerX, centerY);
      context.strokeStyle = color[state];
      context.shadowColor = color[state];
      context.shadowBlur = state === "idle" ? 8 : 15;
      context.lineWidth = 1;

      context.globalAlpha = 0.2;
      context.setLineDash([2, 8]);
      context.lineDashOffset = reducedMotion ? 0 : -phase * 8;
      context.beginPath();
      context.arc(0, 0, baseRadius * 1.48, 0, Math.PI * 2);
      context.stroke();

      context.globalAlpha = 0.48;
      context.setLineDash([24, 15]);
      context.lineDashOffset = reducedMotion ? 0 : phase * 11;
      context.beginPath();
      context.arc(0, 0, baseRadius * 1.18, 0, Math.PI * 2);
      context.stroke();

      context.setLineDash([]);
      const bars = 52;
      for (let index = 0; index < bars; index += 1) {
        const angle = (index / bars) * Math.PI * 2 - Math.PI / 2;
        const wave = Math.abs(Math.sin(index * 0.72 + phase * 4.2));
        const noise = Math.abs(Math.cos(index * 1.17 - phase * 2.6));
        const length = 4 + activity * (8 + wave * 14 + noise * 5);
        const inner = baseRadius * 0.82;
        context.globalAlpha = 0.22 + activity * 0.62;
        context.lineWidth = index % 4 === 0 ? 2 : 1;
        context.beginPath();
        context.moveTo(Math.cos(angle) * inner, Math.sin(angle) * inner);
        context.lineTo(
          Math.cos(angle) * (inner + length),
          Math.sin(angle) * (inner + length),
        );
        context.stroke();
      }

      context.globalAlpha = 0.62;
      context.lineWidth = 1.5;
      context.beginPath();
      context.arc(0, 0, baseRadius * (0.57 + activity * 0.025), 0, Math.PI * 2);
      context.stroke();
      context.restore();

      if (!reducedMotion) {
        phase += 0.012;
        frameId = window.requestAnimationFrame(draw);
      }
    };

    const handleResize = () => {
      resize();
      if (reducedMotion) draw();
    };

    resize();
    draw();
    const observer = new ResizeObserver(handleResize);
    observer.observe(canvas);
    return () => {
      observer.disconnect();
      window.cancelAnimationFrame(frameId);
    };
  }, [activityRef, reducedMotion, state]);

  const voiceCapable = mode !== "text";
  const listening = state === "listening";
  const Icon = listening ? Square : voiceCapable ? Mic : Activity;

  return (
    <div className={`core-visual core-${state}`}>
      <canvas ref={canvasRef} className="core-canvas" aria-hidden="true" />
      <button
        className="core-trigger"
        type="button"
        onClick={onToggleListening}
        disabled={disabled || !voiceCapable}
        aria-label={listening ? "Stop listening" : "Start listening"}
        title={listening ? "Stop listening" : voiceCapable ? "Start listening" : "Text mode"}
      >
        <span className="core-trigger-inner">
          <Icon size={26} strokeWidth={1.55} aria-hidden="true" />
        </span>
      </button>
      <div className="core-readout" aria-live="polite">
        <span>{stateLabel(state)}</span>
        <small>CORE {state === "error" ? "ALERT" : "ONLINE"}</small>
      </div>
    </div>
  );
}

function SystemsPanel({
  services,
  companionReachable,
  sessionId,
  selectedModel,
  voiceOutput,
  statusLoading,
  onRefresh,
  onToggleVoice,
  onClose,
}: {
  services: ServiceStatus;
  companionReachable: boolean | null;
  sessionId: string;
  selectedModel: string;
  voiceOutput: boolean;
  statusLoading: boolean;
  onRefresh: () => void;
  onToggleVoice: () => void;
  onClose?: () => void;
}) {
  const entries = Object.entries(SERVICE_META);
  const readyCount = entries.filter(([key]) => services[key]?.ready).length;

  return (
    <aside className="systems-panel" aria-label="System readiness">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">LOCAL SYSTEMS</span>
          <h2>{readyCount}/{entries.length} ready</h2>
        </div>
        <div className="panel-actions">
          <button
            className="icon-button"
            type="button"
            onClick={onRefresh}
            disabled={statusLoading}
            aria-label="Refresh system status"
            title="Refresh system status"
          >
            <RefreshCw size={17} className={statusLoading ? "spin" : ""} aria-hidden="true" />
          </button>
          {onClose ? (
            <button
              className="icon-button drawer-close"
              type="button"
              onClick={onClose}
              aria-label="Close system panel"
              title="Close system panel"
            >
              <X size={18} aria-hidden="true" />
            </button>
          ) : null}
        </div>
      </div>

      <div className="companion-row">
        {companionReachable ? <Wifi size={16} /> : <WifiOff size={16} />}
        <span>Local companion</span>
        <strong>{companionReachable ? "LINKED" : "OFFLINE"}</strong>
      </div>

      <div className="service-list">
        {entries.map(([key, meta]) => {
          const Icon = meta.icon;
          const ready = Boolean(services[key]?.ready);
          return (
            <div className="service-row" key={key}>
              <Icon size={16} strokeWidth={1.6} aria-hidden="true" />
              <span>{meta.label}</span>
              <span className={`service-state ${ready ? "is-ready" : "is-offline"}`}>
                <i aria-hidden="true" />
                {ready ? "READY" : "OFFLINE"}
              </span>
            </div>
          );
        })}
      </div>

      <div className="systems-section">
        <span className="eyebrow">ACTIVE MODEL</span>
        <div className="system-value">
          <Cpu size={16} aria-hidden="true" />
          <span>{selectedModel ? modelLabel(selectedModel) : "Unavailable"}</span>
        </div>
      </div>

      <div className="systems-section">
        <span className="eyebrow">SESSION</span>
        <div className="system-value session-value">
          <ShieldCheck size={16} aria-hidden="true" />
          <span>{sessionId ? sessionId.slice(0, 12) : "Not paired"}</span>
        </div>
      </div>

      <div className="systems-section voice-output-row">
        <div>
          <span className="eyebrow">VOICE OUTPUT</span>
          <strong>{voiceOutput ? "ENABLED" : "MUTED"}</strong>
        </div>
        <button
          className={`icon-button ${voiceOutput ? "is-active" : ""}`}
          type="button"
          onClick={onToggleVoice}
          aria-label={voiceOutput ? "Mute voice output" : "Enable voice output"}
          title={voiceOutput ? "Mute voice output" : "Enable voice output"}
        >
          {voiceOutput ? <Volume2 size={18} /> : <VolumeX size={18} />}
        </button>
      </div>
    </aside>
  );
}

export default function Home() {
  const [mode, setMode] = useState<Mode>("hybrid");
  const [token, setToken] = useState("");
  const [tokenInput, setTokenInput] = useState("");
  const [sessionId, setSessionId] = useState("");
  const [models, setModels] = useState<ModelOption[]>([]);
  const [selectedModel, setSelectedModel] = useState("");
  const [services, setServices] = useState<ServiceStatus>({});
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [thinking, setThinking] = useState(false);
  const [listening, setListening] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [voiceOutput, setVoiceOutput] = useState(true);
  const [appError, setAppError] = useState<AppError | null>(null);
  const [pairingError, setPairingError] = useState("");
  const [pairingOpen, setPairingOpen] = useState(true);
  const [pairingBusy, setPairingBusy] = useState(false);
  const [booting, setBooting] = useState(true);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [statusLoading, setStatusLoading] = useState(false);
  const [sessionLoading, setSessionLoading] = useState(false);
  const [companionReachable, setCompanionReachable] = useState<boolean | null>(null);
  const [systemsOpen, setSystemsOpen] = useState(false);
  const [reducedMotion, setReducedMotion] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const [now, setNow] = useState(Date.now());

  const transcriptRef = useRef<HTMLDivElement>(null);
  const pairingPanelRef = useRef<HTMLElement>(null);
  const tokenInputRef = useRef<HTMLInputElement>(null);
  const tokenRef = useRef("");
  const sessionRef = useRef("");
  const recordingRef = useRef<RecordingSession | null>(null);
  const activityRef = useRef(0);
  const requestAbortRef = useRef<AbortController | null>(null);
  const currentAudioRef = useRef<HTMLAudioElement | null>(null);
  const playbackCancelRef = useRef<(() => void) | null>(null);
  const speechChainRef = useRef<Promise<void>>(Promise.resolve());
  const speechEpochRef = useRef(0);
  const speechSequenceRef = useRef(0);
  const lastFailedInputRef = useRef("");
  const lastSpeechTextRef = useRef("");

  const paired = Boolean(token && sessionId);
  const state: JarvisState = appError
    ? "error"
    : listening
      ? "listening"
      : speaking
        ? "speaking"
        : thinking
          ? "thinking"
          : "idle";

  useEffect(() => {
    tokenRef.current = token;
  }, [token]);

  useEffect(() => {
    sessionRef.current = sessionId;
  }, [sessionId]);

  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReducedMotion(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    const storedMode = sessionStorage.getItem(MODE_STORAGE_KEY);
    if (storedMode === "text" || storedMode === "voice" || storedMode === "hybrid") {
      // Browser session preferences are intentionally applied after hydration.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setMode(storedMode);
    }

    const storedToken = sessionStorage.getItem(TOKEN_STORAGE_KEY) ?? "";
    void probeCompanion();
    if (storedToken) void establishPairing(storedToken, false);
    else setBooting(false);
    // Pairing initialization is intentionally run once for this browser session.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!paired) return;
    const interval = window.setInterval(() => void refreshStatus(false), 15_000);
    return () => window.clearInterval(interval);
    // refreshStatus reads the current token through tokenRef.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paired]);

  useEffect(() => {
    const interval = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(interval);
  }, []);

  useEffect(() => {
    transcriptRef.current?.scrollTo({
      top: transcriptRef.current.scrollHeight,
      behavior: reducedMotion ? "auto" : "smooth",
    });
  }, [messages, reducedMotion]);

  useEffect(() => {
    if (!listening) return;
    const started = Date.now();
    const interval = window.setInterval(() => {
      setRecordingSeconds(Math.floor((Date.now() - started) / 1000));
    }, 250);
    return () => window.clearInterval(interval);
  }, [listening]);

  useEffect(() => {
    sessionStorage.setItem(MODE_STORAGE_KEY, mode);
  }, [mode]);

  useEffect(() => {
    if (!pairingOpen) return;
    const panel = pairingPanelRef.current;
    if (!panel) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const focusFrame = window.requestAnimationFrame(() => tokenInputRef.current?.focus());

    const containFocus = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Tab") return;
      const focusable = Array.from(
        panel.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((element) => element.offsetParent !== null);
      if (!focusable.length) {
        event.preventDefault();
        return;
      }

      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", containFocus);
    return () => {
      window.cancelAnimationFrame(focusFrame);
      document.removeEventListener("keydown", containFocus);
      if (previousFocus?.isConnected) previousFocus.focus();
    };
  }, [pairingOpen]);

  useEffect(() => {
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (systemsOpen) setSystemsOpen(false);
      else if (pairingOpen && paired) setPairingOpen(false);
      else if (listening) void stopListening(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
    // Keyboard actions follow the currently rendered state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listening, paired, pairingOpen, systemsOpen]);

  useEffect(() => {
    return () => {
      requestAbortRef.current?.abort();
      playbackCancelRef.current?.();
      currentAudioRef.current?.pause();
      const recording = recordingRef.current;
      if (recording) {
        window.clearTimeout(recording.timeoutId);
        window.cancelAnimationFrame(recording.frameId);
        recording.stream.getTracks().forEach((track) => track.stop());
        void recording.context.close();
      }
    };
  }, []);

  async function probeCompanion() {
    try {
      const response = await fetch(`${API_BASE}/api/health`, { cache: "no-store" });
      setCompanionReachable(response.ok);
      return response.ok;
    } catch {
      setCompanionReachable(false);
      return false;
    }
  }

  function normalizeError(error: unknown, area: ErrorArea): AppError {
    if (error instanceof JarvisApiError) {
      return { code: error.code, message: error.message, area };
    }
    if (error instanceof Error) {
      return { code: "unexpected_error", message: error.message, area };
    }
    return { code: "unexpected_error", message: "An unexpected error occurred.", area };
  }

  function handleUnauthorized(error: unknown) {
    if (!(error instanceof JarvisApiError) || error.status !== 401) return false;
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    setToken("");
    setSessionId("");
    tokenRef.current = "";
    sessionRef.current = "";
    setPairingOpen(true);
    setPairingError("The local access token was rejected.");
    return true;
  }

  async function establishPairing(candidate: string, persist = true) {
    const cleanToken = candidate.trim();
    if (!cleanToken) {
      setPairingError("A local access token is required.");
      return;
    }

    setPairingBusy(true);
    setPairingError("");
    setAppError(null);
    try {
      const [statusData, modelsData, sessionData] = await Promise.all([
        readJson<{ ready: boolean; services: ServiceStatus }>("/api/status", cleanToken),
        readJson<{ models: ModelOption[] }>("/api/models", cleanToken),
        readJson<{ session_id: string }>("/api/sessions", cleanToken, {
          method: "POST",
        }),
      ]);

      if (!modelsData.models.length) {
        throw new JarvisApiError(
          "models_unavailable",
          "No installed Ollama response models were found.",
          503,
        );
      }

      const selected =
        modelsData.models.find((model) => model.selected)?.name ?? modelsData.models[0].name;
      setToken(cleanToken);
      setSessionId(sessionData.session_id);
      setServices(statusData.services);
      setModels(modelsData.models);
      setSelectedModel(selected);
      setCompanionReachable(true);
      setPairingOpen(false);
      setTokenInput("");
      tokenRef.current = cleanToken;
      sessionRef.current = sessionData.session_id;
      if (persist) sessionStorage.setItem(TOKEN_STORAGE_KEY, cleanToken);
    } catch (error) {
      setCompanionReachable(error instanceof JarvisApiError && error.status === 401 ? true : false);
      setPairingError(normalizeError(error, "connection").message);
      if (!persist) sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    } finally {
      setPairingBusy(false);
      setBooting(false);
    }
  }

  async function refreshStatus(showError = true) {
    if (!tokenRef.current) return;
    setStatusLoading(true);
    try {
      const data = await readJson<{ ready: boolean; services: ServiceStatus }>(
        "/api/status",
        tokenRef.current,
      );
      setServices(data.services);
      setCompanionReachable(true);
    } catch (error) {
      if (!handleUnauthorized(error)) {
        setCompanionReachable(false);
        if (showError) setAppError(normalizeError(error, "connection"));
      }
    } finally {
      setStatusLoading(false);
    }
  }

  async function refreshModels(showError = true) {
    if (!tokenRef.current) return;
    setModelsLoading(true);
    try {
      const data = await readJson<{ models: ModelOption[] }>("/api/models", tokenRef.current);
      setModels(data.models);
      if (!data.models.some((model) => model.name === selectedModel)) {
        setSelectedModel(data.models.find((model) => model.selected)?.name ?? data.models[0]?.name ?? "");
      }
    } catch (error) {
      if (!handleUnauthorized(error) && showError) {
        setAppError(normalizeError(error, "connection"));
      }
    } finally {
      setModelsLoading(false);
    }
  }

  async function refreshAll() {
    setAppError(null);
    await Promise.all([refreshStatus(true), refreshModels(true)]);
  }

  function stopSpeech() {
    speechEpochRef.current += 1;
    speechChainRef.current = Promise.resolve();
    playbackCancelRef.current?.();
    playbackCancelRef.current = null;
    const audio = currentAudioRef.current;
    if (audio) {
      audio.pause();
      audio.currentTime = 0;
      currentAudioRef.current = null;
    }
    setSpeaking(false);
    activityRef.current = 0;
  }

  async function playSpeechChunk(text: string, sequence: number, epoch: number) {
    if (speechEpochRef.current !== epoch || !sessionRef.current || !tokenRef.current) return;
    const response = await jarvisFetch("/api/tts", tokenRef.current, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionRef.current,
        sequence,
        text,
      }),
    });
    const blob = await response.blob();
    if (speechEpochRef.current !== epoch) return;

    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    currentAudioRef.current = audio;
    setSpeaking(true);

    let cancelled = false;
    let settled = false;
    let resolvePlayback!: (error: Error | null) => void;
    const playbackComplete = new Promise<Error | null>((resolve) => {
      resolvePlayback = resolve;
    });
    const settlePlayback = (error: Error | null = null) => {
      if (settled) return;
      settled = true;
      resolvePlayback(error);
    };
    const handleEnded = () => settlePlayback();
    const handleError = () => settlePlayback(new Error("Browser audio playback failed."));
    const cancelPlayback = () => {
      cancelled = true;
      settlePlayback();
    };
    audio.addEventListener("ended", handleEnded);
    audio.addEventListener("error", handleError);
    playbackCancelRef.current = cancelPlayback;

    try {
      await audio.play();
      const playbackError = await playbackComplete;
      if (playbackError && !cancelled) throw playbackError;
    } catch (error) {
      if (!cancelled) throw error;
    } finally {
      settlePlayback();
      audio.removeEventListener("ended", handleEnded);
      audio.removeEventListener("error", handleError);
      if (playbackCancelRef.current === cancelPlayback) playbackCancelRef.current = null;
      if (currentAudioRef.current === audio) {
        currentAudioRef.current = null;
        setSpeaking(false);
      }
      URL.revokeObjectURL(url);
    }
  }

  function queueSpeech(text: string, reset = false) {
    const chunks = splitSpeech(text);
    if (!chunks.length || !voiceOutput || mode === "text") return;
    if (reset) stopSpeech();
    const epoch = speechEpochRef.current;
    lastSpeechTextRef.current = text;

    for (const chunk of chunks) {
      const sequence = speechSequenceRef.current;
      speechSequenceRef.current += 1;
      const task = async () => {
        if (speechEpochRef.current !== epoch) return;
        try {
          await playSpeechChunk(chunk, sequence, epoch);
        } catch (error) {
          if (speechEpochRef.current === epoch) {
            setAppError(normalizeError(error, "tts"));
          }
        }
      };
      speechChainRef.current = speechChainRef.current.then(task, task);
    }
  }

  function updateMessage(messageId: string, update: (message: ChatMessage) => ChatMessage) {
    setMessages((current) =>
      current.map((message) => (message.id === messageId ? update(message) : message)),
    );
  }

  async function submitChat(rawMessage: string, addUserMessage = true) {
    const message = rawMessage.trim();
    if (!message || !paired || !selectedModel || thinking || recordingRef.current) return;

    setAppError(null);
    lastFailedInputRef.current = message;
    if (addUserMessage) {
      setMessages((current) => [
        ...current,
        { id: makeId("user"), role: "user", text: message, createdAt: Date.now() },
      ]);
    }
    setInput("");

    const assistantId = makeId("assistant");
    setMessages((current) => [
      ...current,
      {
        id: assistantId,
        role: "assistant",
        text: "",
        createdAt: Date.now(),
        streaming: true,
        approvals: [],
      },
    ]);
    setThinking(true);
    let streamedText = "";
    let completed = false;
    let queuedSentence = false;
    const shouldSpeak = mode !== "text" && voiceOutput;
    const controller = new AbortController();
    requestAbortRef.current = controller;

    try {
      const response = await jarvisFetch("/api/chat", tokenRef.current, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: sessionRef.current,
          message,
          model: selectedModel,
        }),
        signal: controller.signal,
      });

      await consumeSse(response, async ({ event, data }) => {
        if (event === "state") return;

        if (event === "sentence") {
          const sentence = typeof data.text === "string" ? data.text.trim() : "";
          if (!sentence) return;
          streamedText = appendSentence(streamedText, sentence);
          updateMessage(assistantId, (current) => ({ ...current, text: streamedText }));
          if (shouldSpeak) {
            queuedSentence = true;
            queueSpeech(sentence);
          }
          return;
        }

        if (event === "command_confirmation") {
          const approval: CommandApproval = {
            approvalId: String(data.approval_id ?? ""),
            command: String(data.command ?? ""),
            expiresAt: Number(data.expires_at ?? Date.now() / 1000) * 1000,
            status: "pending",
          };
          updateMessage(assistantId, (current) => ({
            ...current,
            approvals: [...(current.approvals ?? []), approval],
          }));
          return;
        }

        if (event === "done") {
          const finalText = typeof data.text === "string" && data.text.trim() ? data.text.trim() : streamedText;
          streamedText = finalText;
          completed = true;
          updateMessage(assistantId, (current) => ({
            ...current,
            text: finalText,
            route: typeof data.route === "string" ? data.route : undefined,
            streaming: false,
          }));
          if (shouldSpeak && !queuedSentence && finalText) queueSpeech(finalText);
          return;
        }

        if (event === "error") {
          throw new JarvisApiError(
            String(data.code ?? "generation_failed"),
            String(data.message ?? "Jarvis could not complete the response."),
            response.status,
          );
        }
      });

      if (!completed) {
        updateMessage(assistantId, (current) => ({ ...current, streaming: false }));
        if (!streamedText) {
          throw new JarvisApiError(
            "incomplete_stream",
            "Jarvis ended the response before completion.",
            response.status,
          );
        }
      }
      lastFailedInputRef.current = "";
    } catch (error) {
      if (isAbortError(error)) return;
      if (!handleUnauthorized(error)) setAppError(normalizeError(error, "chat"));
      updateMessage(assistantId, (current) => ({ ...current, streaming: false }));
      setMessages((current) =>
        current.filter((item) => item.id !== assistantId || item.text || item.approvals?.length),
      );
    } finally {
      if (requestAbortRef.current === controller) requestAbortRef.current = null;
      setThinking(false);
    }
  }

  async function startListening() {
    if (!paired || mode === "text" || thinking || recordingRef.current) return;
    setAppError(null);
    stopSpeech();

    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error("Microphone capture is not available in this browser.");
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      const AudioContextClass =
        window.AudioContext ??
        (window as typeof window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!AudioContextClass) {
        stream.getTracks().forEach((track) => track.stop());
        throw new Error("Web Audio is not available in this browser.");
      }

      const context = new AudioContextClass();
      const source = context.createMediaStreamSource(stream);
      const analyser = context.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.7;
      const processor = context.createScriptProcessor(4096, 1, 1);
      const sink = context.createGain();
      sink.gain.value = 0;
      const chunks: Float32Array[] = [];
      processor.onaudioprocess = (event) => {
        chunks.push(new Float32Array(event.inputBuffer.getChannelData(0)));
      };
      source.connect(analyser);
      source.connect(processor);
      processor.connect(sink);
      sink.connect(context.destination);

      const levels = new Uint8Array(analyser.frequencyBinCount);
      const updateLevel = () => {
        analyser.getByteFrequencyData(levels);
        const average = levels.reduce((sum, value) => sum + value, 0) / levels.length / 255;
        activityRef.current += (Math.min(1, average * 2.8) - activityRef.current) * 0.24;
        const current = recordingRef.current;
        if (current) current.frameId = window.requestAnimationFrame(updateLevel);
      };
      const timeoutId = window.setTimeout(() => void stopListening(true), MAX_RECORDING_MS);
      recordingRef.current = {
        stream,
        context,
        source,
        analyser,
        processor,
        sink,
        chunks,
        frameId: window.requestAnimationFrame(updateLevel),
        timeoutId,
        sampleRate: context.sampleRate,
      };
      setRecordingSeconds(0);
      setListening(true);
    } catch (error) {
      setAppError(normalizeError(error, "stt"));
      setRecordingSeconds(0);
      setListening(false);
    }
  }

  async function stopListening(submit = true) {
    const recording = recordingRef.current;
    if (!recording) return;
    recordingRef.current = null;
    window.clearTimeout(recording.timeoutId);
    window.cancelAnimationFrame(recording.frameId);
    recording.processor.onaudioprocess = null;
    recording.source.disconnect();
    recording.processor.disconnect();
    recording.sink.disconnect();
    recording.stream.getTracks().forEach((track) => track.stop());
    await recording.context.close();
    setRecordingSeconds(0);
    setListening(false);
    activityRef.current = 0;
    if (!submit) return;

    try {
      const samples = joinAudioChunks(recording.chunks);
      if (samples.length < recording.sampleRate * 0.18) {
        throw new Error("No usable speech was captured.");
      }
      const wav = encodeWav(downsample(samples, recording.sampleRate, TARGET_SAMPLE_RATE));
      setThinking(true);
      const response = await jarvisFetch("/api/stt", tokenRef.current, {
        method: "POST",
        headers: { "Content-Type": "audio/wav" },
        body: wav,
      });
      const result = (await response.json()) as { text?: string };
      const transcript = result.text?.trim() ?? "";
      if (!transcript) {
        throw new JarvisApiError(
          "empty_transcript",
          "No speech was detected in the recording.",
          response.status,
        );
      }
      setThinking(false);
      await submitChat(transcript);
    } catch (error) {
      if (!handleUnauthorized(error)) setAppError(normalizeError(error, "stt"));
    } finally {
      setThinking(false);
    }
  }

  async function toggleListening() {
    if (recordingRef.current) await stopListening(true);
    else await startListening();
  }

  async function executeApproval(messageId: string, approval: CommandApproval) {
    if (!sessionRef.current || approval.status !== "pending") return;
    setAppError(null);
    updateMessage(messageId, (message) => ({
      ...message,
      approvals: message.approvals?.map((item) =>
        item.approvalId === approval.approvalId ? { ...item, status: "executing" } : item,
      ),
    }));

    try {
      const result = await readJson<{ command: string; output: string }>(
        `/api/commands/${encodeURIComponent(approval.approvalId)}/execute`,
        tokenRef.current,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: sessionRef.current }),
        },
      );
      updateMessage(messageId, (message) => ({
        ...message,
        approvals: message.approvals?.map((item) =>
          item.approvalId === approval.approvalId
            ? { ...item, status: "executed", output: result.output }
            : item,
        ),
      }));
      setMessages((current) => [
        ...current,
        {
          id: makeId("tool"),
          role: "tool",
          text: result.output || "Command completed without output.",
          createdAt: Date.now(),
        },
      ]);
    } catch (error) {
      if (!handleUnauthorized(error)) setAppError(normalizeError(error, "chat"));
      updateMessage(messageId, (message) => ({
        ...message,
        approvals: message.approvals?.map((item) =>
          item.approvalId === approval.approvalId ? { ...item, status: "failed" } : item,
        ),
      }));
    }
  }

  function dismissApproval(messageId: string, approvalId: string) {
    updateMessage(messageId, (message) => ({
      ...message,
      approvals: message.approvals?.map((item) =>
        item.approvalId === approvalId ? { ...item, status: "dismissed" } : item,
      ),
    }));
  }

  async function newSession() {
    if (!tokenRef.current || thinking || listening) return;
    setSessionLoading(true);
    setAppError(null);
    stopSpeech();
    requestAbortRef.current?.abort();
    try {
      if (sessionRef.current) {
        try {
          await jarvisFetch(`/api/sessions/${encodeURIComponent(sessionRef.current)}`, tokenRef.current, {
            method: "DELETE",
          });
        } catch (error) {
          if (!(error instanceof JarvisApiError) || error.status !== 404) throw error;
        }
      }
      const data = await readJson<{ session_id: string }>("/api/sessions", tokenRef.current, {
        method: "POST",
      });
      setSessionId(data.session_id);
      sessionRef.current = data.session_id;
      setMessages([]);
      lastFailedInputRef.current = "";
      lastSpeechTextRef.current = "";
    } catch (error) {
      if (!handleUnauthorized(error)) setAppError(normalizeError(error, "session"));
    } finally {
      setSessionLoading(false);
    }
  }

  function disconnect() {
    requestAbortRef.current?.abort();
    stopSpeech();
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    setToken("");
    setSessionId("");
    setModels([]);
    setSelectedModel("");
    setServices({});
    setMessages([]);
    setPairingError("");
    setTokenInput("");
    setPairingOpen(true);
    tokenRef.current = "";
    sessionRef.current = "";
  }

  async function handleRetry() {
    const error = appError;
    setAppError(null);
    if (!error) return;
    if (error.area === "chat" && lastFailedInputRef.current) {
      await submitChat(lastFailedInputRef.current, false);
      return;
    }
    if (error.area === "tts" && lastSpeechTextRef.current) {
      queueSpeech(lastSpeechTextRef.current, true);
      return;
    }
    if (error.area === "stt" && mode !== "text") {
      await startListening();
      return;
    }
    await refreshAll();
  }

  function handleComposerSubmit(event: FormEvent) {
    event.preventDefault();
    void submitChat(input);
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submitChat(input);
    }
  }

  function handleModeChange(nextMode: Mode) {
    if (nextMode === mode) return;
    if (recordingRef.current) void stopListening(false);
    stopSpeech();
    setMode(nextMode);
  }

  function toggleVoiceOutput() {
    if (voiceOutput) stopSpeech();
    setVoiceOutput(!voiceOutput);
  }

  const sortedMessages = messages.map((message) => ({
    ...message,
    approvals: message.approvals?.map((approval) =>
      approval.status === "pending" && approval.expiresAt <= now
        ? { ...approval, status: "expired" as const }
        : approval,
    ),
  }));

  return (
    <main className={`jarvis-app state-${state}`}>
      <AmbientField state={state} reducedMotion={reducedMotion} />

      <header className="topbar">
        <div className="brand-lockup" aria-label="Project Jarvis">
          <span className="brand-mark" aria-hidden="true">
            <Activity size={20} strokeWidth={1.7} />
          </span>
          <div>
            <strong>PROJECT JARVIS</strong>
            <span>LOCAL INTELLIGENCE SYSTEM</span>
          </div>
        </div>

        <div className="mode-switch" role="group" aria-label="Interaction mode">
          {MODE_OPTIONS.map((option) => {
            const Icon = option.icon;
            return (
              <button
                key={option.value}
                type="button"
                className={mode === option.value ? "is-selected" : ""}
                onClick={() => handleModeChange(option.value)}
                aria-pressed={mode === option.value}
              >
                <Icon size={16} strokeWidth={1.8} aria-hidden="true" />
                <span>{option.label}</span>
              </button>
            );
          })}
        </div>

        <div className="topbar-actions">
          <label className="model-picker">
            <Cpu size={16} aria-hidden="true" />
            <span>Response model</span>
            <select
              value={selectedModel}
              onChange={(event) => setSelectedModel(event.target.value)}
              disabled={!paired || !models.length || thinking || modelsLoading}
              aria-label="Response model"
            >
              {!models.length ? <option value="">No local models</option> : null}
              {models.map((model) => (
                <option key={model.name} value={model.name}>
                  {modelLabel(model.name)}
                </option>
              ))}
            </select>
          </label>
          <button
            className="icon-button mobile-systems-button"
            type="button"
            onClick={() => setSystemsOpen(true)}
            aria-label="Open system status"
            title="System status"
          >
            <PanelRight size={18} aria-hidden="true" />
          </button>
          <button
            className="icon-button"
            type="button"
            onClick={() => void newSession()}
            disabled={!paired || thinking || listening || sessionLoading}
            aria-label="Start new session"
            title="New session"
          >
            {sessionLoading ? <Loader2 className="spin" size={18} /> : <Plus size={18} />}
          </button>
          <button
            className={`pair-button ${paired ? "is-paired" : ""}`}
            type="button"
            onClick={() => setPairingOpen(true)}
            aria-label={paired ? "Manage local pairing" : "Pair local companion"}
          >
            {paired ? <ShieldCheck size={16} /> : <KeyRound size={16} />}
            <span>{paired ? "PAIRED" : "PAIR"}</span>
          </button>
        </div>
      </header>

      <section className="workspace">
        <section className="core-stage" aria-label={`Jarvis is ${stateLabel(state).toLowerCase()}`}>
          <div className="core-stage-heading">
            <span>NEURAL CORE</span>
            <strong className={`live-state live-${state}`}>
              <i aria-hidden="true" />
              {stateLabel(state).toUpperCase()}
            </strong>
          </div>
          <CoreVisualizer
            state={state}
            mode={mode}
            activityRef={activityRef}
            reducedMotion={reducedMotion}
            disabled={!paired || thinking || (speaking && !listening)}
            onToggleListening={() => void toggleListening()}
          />
          <div className="core-telemetry" aria-hidden="true">
            <span>LINK <b>{companionReachable ? "LOCAL" : "NONE"}</b></span>
            <span>MODE <b>{mode.toUpperCase()}</b></span>
            <span>VOICE <b>{voiceOutput ? "ON" : "OFF"}</b></span>
          </div>
        </section>

        <section className="conversation-panel" aria-label="Conversation">
          <div className="conversation-heading">
            <div>
              <span className="eyebrow">ACTIVE SESSION</span>
              <h1>Conversation</h1>
            </div>
            <div className="conversation-status" aria-live="polite">
              <span className={`status-pulse pulse-${state}`} aria-hidden="true" />
              {stateLabel(state)}
            </div>
          </div>

          {appError ? (
            <div className="error-banner" role="alert">
              <AlertTriangle size={18} aria-hidden="true" />
              <div>
                <strong>{appError.code.replaceAll("_", " ").toUpperCase()}</strong>
                <span>{appError.message}</span>
              </div>
              <button
                className="icon-button"
                type="button"
                onClick={() => void handleRetry()}
                aria-label="Retry failed action"
                title="Retry"
              >
                <RefreshCw size={17} aria-hidden="true" />
              </button>
              <button
                className="icon-button"
                type="button"
                onClick={() => setAppError(null)}
                aria-label="Dismiss error"
                title="Dismiss"
              >
                <X size={17} aria-hidden="true" />
              </button>
            </div>
          ) : null}

          <div className="transcript" ref={transcriptRef} aria-live="polite" aria-relevant="additions text">
            {!sortedMessages.length ? (
              <div className="empty-session">
                <div className="empty-line" />
                <Activity size={24} strokeWidth={1.35} aria-hidden="true" />
                <span>{paired ? "SESSION READY" : "LOCAL PAIRING REQUIRED"}</span>
                <div className="empty-line" />
              </div>
            ) : null}

            {sortedMessages.map((message) => (
              <article className={`message message-${message.role}`} key={message.id}>
                <div className="message-meta">
                  <strong>
                    {message.role === "user" ? "YOU" : message.role === "assistant" ? "JARVIS" : "COMMAND OUTPUT"}
                  </strong>
                  {message.route ? <span>{message.route.toUpperCase()}</span> : null}
                  <time dateTime={new Date(message.createdAt).toISOString()}>
                    {formatClock(message.createdAt)}
                  </time>
                </div>
                <div className="message-body">
                  {message.text ? <p>{message.text}</p> : null}
                  {message.streaming ? (
                    <span className="streaming-indicator" aria-label="Jarvis is generating a response">
                      <i />
                      <i />
                      <i />
                    </span>
                  ) : null}
                  {message.role === "assistant" && message.text && mode !== "text" ? (
                    <button
                      className="message-audio-button"
                      type="button"
                      onClick={() => queueSpeech(message.text, true)}
                      disabled={!voiceOutput || speaking}
                      aria-label="Play this response"
                      title="Play response"
                    >
                      <Play size={14} fill="currentColor" aria-hidden="true" />
                    </button>
                  ) : null}
                </div>

                {message.approvals?.map((approval) => {
                  const remaining = Math.max(0, Math.ceil((approval.expiresAt - now) / 1000));
                  return (
                    <div className={`command-approval approval-${approval.status}`} key={approval.approvalId}>
                      <div className="command-heading">
                        <Terminal size={16} aria-hidden="true" />
                        <span>COMMAND CONFIRMATION</span>
                        <strong>
                          {approval.status === "pending"
                            ? `${remaining}s`
                            : approval.status.toUpperCase()}
                        </strong>
                      </div>
                      <code>{approval.command}</code>
                      {approval.status === "pending" ? (
                        <div className="command-actions">
                          <button
                            className="command-run"
                            type="button"
                            onClick={() => void executeApproval(message.id, approval)}
                          >
                            <Play size={15} fill="currentColor" aria-hidden="true" />
                            Execute
                          </button>
                          <button
                            className="command-dismiss"
                            type="button"
                            onClick={() => dismissApproval(message.id, approval.approvalId)}
                          >
                            <X size={15} aria-hidden="true" />
                            Dismiss
                          </button>
                        </div>
                      ) : null}
                      {approval.status === "executing" ? (
                        <div className="command-progress">
                          <Loader2 className="spin" size={15} aria-hidden="true" />
                          Executing
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </article>
            ))}
          </div>

          {mode === "voice" ? (
            <div className={`voice-composer ${listening ? "is-listening" : ""}`}>
              <button
                className="voice-action"
                type="button"
                onClick={() => void toggleListening()}
                disabled={!paired || thinking}
                aria-label={listening ? "Stop and send recording" : "Start voice input"}
              >
                {listening ? <Square size={21} fill="currentColor" /> : <Mic size={22} />}
              </button>
              <div>
                <strong>{listening ? "LISTENING" : thinking ? "PROCESSING" : "VOICE CHANNEL READY"}</strong>
                <span>{listening ? `${recordingSeconds}s / 60s` : selectedModel ? modelLabel(selectedModel) : "NO MODEL"}</span>
              </div>
              <div className="voice-meter" aria-hidden="true">
                {Array.from({ length: 12 }, (_, index) => (
                  <i key={index} style={{ animationDelay: `${index * -55}ms` }} />
                ))}
              </div>
            </div>
          ) : (
            <form className={`composer composer-${mode}`} onSubmit={handleComposerSubmit}>
              {mode === "hybrid" ? (
                <button
                  className={`icon-button composer-mic ${listening ? "is-recording" : ""}`}
                  type="button"
                  onClick={() => void toggleListening()}
                  disabled={!paired || thinking}
                  aria-label={listening ? "Stop and send recording" : "Start voice input"}
                  title={listening ? "Stop recording" : "Voice input"}
                >
                  {listening ? <Square size={18} fill="currentColor" /> : <Mic size={19} />}
                </button>
              ) : null}
              <textarea
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={handleComposerKeyDown}
                placeholder={listening ? `Listening · ${recordingSeconds}s` : "Message Jarvis"}
                aria-label="Message Jarvis"
                rows={1}
                maxLength={12_000}
                disabled={!paired || listening}
              />
              <button
                className="send-button"
                type="submit"
                disabled={!paired || !input.trim() || thinking || listening || !selectedModel}
                aria-label="Send message"
                title="Send message"
              >
                {thinking ? <Loader2 className="spin" size={19} /> : <Send size={19} />}
              </button>
            </form>
          )}
        </section>

        <div className="desktop-systems">
          <SystemsPanel
            services={services}
            companionReachable={companionReachable}
            sessionId={sessionId}
            selectedModel={selectedModel}
            voiceOutput={voiceOutput}
            statusLoading={statusLoading || modelsLoading}
            onRefresh={() => void refreshAll()}
            onToggleVoice={toggleVoiceOutput}
          />
        </div>
      </section>

      {systemsOpen ? (
        <div className="drawer-layer">
          <button
            className="layer-scrim"
            type="button"
            onClick={() => setSystemsOpen(false)}
            aria-label="Close system status"
          />
          <div className="drawer-surface">
            <SystemsPanel
              services={services}
              companionReachable={companionReachable}
              sessionId={sessionId}
              selectedModel={selectedModel}
              voiceOutput={voiceOutput}
              statusLoading={statusLoading || modelsLoading}
              onRefresh={() => void refreshAll()}
              onToggleVoice={toggleVoiceOutput}
              onClose={() => setSystemsOpen(false)}
            />
          </div>
        </div>
      ) : null}

      {pairingOpen ? (
        <div className="pairing-layer">
          {paired ? (
            <button
              className="layer-scrim"
              type="button"
              onClick={() => setPairingOpen(false)}
              aria-label="Close pairing panel"
            />
          ) : null}
          <section
            ref={pairingPanelRef}
            className="pairing-panel"
            role="dialog"
            aria-modal="true"
            aria-labelledby="pairing-title"
          >
            <div className="pairing-heading">
              <span className="pairing-icon"><KeyRound size={20} aria-hidden="true" /></span>
              <div>
                <span className="eyebrow">SECURE LOCAL LINK</span>
                <h2 id="pairing-title">Pair Jarvis</h2>
              </div>
              {paired ? (
                <button
                  className="icon-button"
                  type="button"
                  onClick={() => setPairingOpen(false)}
                  aria-label="Close pairing panel"
                  title="Close"
                >
                  <X size={18} />
                </button>
              ) : null}
            </div>

            <div className={`pairing-status ${companionReachable ? "is-online" : "is-offline"}`}>
              {companionReachable ? <Wifi size={17} /> : <WifiOff size={17} />}
              <span>LOCAL COMPANION</span>
              <strong>{companionReachable ? "DETECTED" : "NOT DETECTED"}</strong>
              <button
                className="icon-button"
                type="button"
                onClick={() => void probeCompanion()}
                aria-label="Retry companion detection"
                title="Retry companion detection"
              >
                <RefreshCw size={16} />
              </button>
            </div>

            <form
              className="pairing-form"
              onSubmit={(event) => {
                event.preventDefault();
                void establishPairing(tokenInput, true);
              }}
            >
              <label htmlFor="local-token">Local access token</label>
              <div className="token-input-wrap">
                <ShieldCheck size={17} aria-hidden="true" />
                <input
                  ref={tokenInputRef}
                  id="local-token"
                  type="password"
                  value={tokenInput}
                  onChange={(event) => setTokenInput(event.target.value)}
                  placeholder={paired ? "Enter replacement token" : "Bearer token"}
                  autoComplete="off"
                  spellCheck={false}
                />
              </div>
              {pairingError ? (
                <div className="pairing-error" role="alert">
                  <AlertTriangle size={16} aria-hidden="true" />
                  <span>{pairingError}</span>
                </div>
              ) : null}
              <div className="pairing-actions">
                {paired ? (
                  <button className="disconnect-button" type="button" onClick={disconnect}>
                    <Trash2 size={16} aria-hidden="true" />
                    Disconnect
                  </button>
                ) : null}
                <button
                  className="connect-button"
                  type="submit"
                  disabled={!tokenInput.trim() || pairingBusy || booting}
                >
                  {pairingBusy || booting ? (
                    <Loader2 className="spin" size={17} aria-hidden="true" />
                  ) : (
                    <Check size={17} aria-hidden="true" />
                  )}
                  {paired ? "Replace token" : "Connect"}
                </button>
              </div>
            </form>
          </section>
        </div>
      ) : null}
    </main>
  );
}
