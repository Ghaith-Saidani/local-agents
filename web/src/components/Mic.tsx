import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import Icon from "./Icon";

/**
 * Microphone button: click to talk, click again to stop. The recording is sent to Vision
 * on your PC (never elsewhere) and comes back as text. Needs https or localhost, which
 * is why the phone uses the Tailscale address.
 */
export default function Mic({ onText, disabled }: { onText: (text: string, lang: string) => void; disabled?: boolean }) {
  const [state, setState] = useState<"idle" | "recording" | "reading">("idle");
  const [error, setError] = useState("");
  const recorder = useRef<MediaRecorder | null>(null);
  const [talking, setTalking] = useState(false); // Vision is reading an answer aloud
  useEffect(() => {
    listeners.add(setTalking);
    return () => {
      listeners.delete(setTalking);
    };
  }, []);

  const start = async () => {
    setError("");
    try {
      api.warm().catch(() => {}); // the model loads while you speak
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const rec = new MediaRecorder(stream);
      const parts: Blob[] = [];
      rec.ondataavailable = (e) => parts.push(e.data);
      rec.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setState("reading");
        try {
          const r = await api.transcribe(new Blob(parts, { type: rec.mimeType }));
          if (r.text.trim()) onText(r.text.trim(), r.language);
          else setError("Nothing heard");
        } catch (err) {
          setError(String(err));
        } finally {
          setState("idle");
        }
      };
      recorder.current = rec;
      rec.start();
      setState("recording");
    } catch (err) {
      setError(navigator.mediaDevices ? String(err) : "The microphone needs https (use the Tailscale address on the phone)");
    }
  };

  const label = talking ? <Icon name="stop" /> : { idle: <Icon name="mic" />, recording: <Icon name="stop" />, reading: "…" }[state];
  const title = talking ? "Stop speaking" : { idle: "Talk (click, speak, click again)", recording: "Stop and send", reading: "Reading your voice…" }[state];
  return (
    <span className="mic">
      <button className={`btn mic-btn ${state}`} title={error || title} disabled={!talking && (disabled || state === "reading")}
        onClick={() => (talking ? stopSpeaking() : state === "recording" ? recorder.current?.stop() : start())}>
        {label}
      </button>
      {error && <span className="error-text small">{error}</span>}
    </span>
  );
}

// ---------- reading answers aloud ----------

let reading = 0; // id of the current reading: a new one, or stopSpeaking(), ends the old one
let playing: HTMLAudioElement | null = null;
const listeners = new Set<(on: boolean) => void>();

function setPlaying(audio: HTMLAudioElement | null) {
  playing = audio;
  listeners.forEach((l) => l(audio !== null));
}

export function stopSpeaking() {
  reading++;
  playing?.pause(); // also ends the play() promise below
  setPlaying(null);
}

function play(blob: Blob): Promise<void> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    const done = () => {
      URL.revokeObjectURL(url);
      resolve();
    };
    audio.onended = audio.onpause = audio.onerror = done;
    setPlaying(audio);
    audio.play().catch(done);
  });
}

/** Read the whole answer aloud (Piper voice, made on the PC), sentence by sentence:
 * the next part is fetched while one plays, so speech starts quickly. */
export async function speak(text: string, language: string): Promise<void> {
  stopSpeaking();
  const id = reading;
  let next = api.speak(text, language, 0);
  try {
    for (let part = 0; ; part++) {
      const { audio, parts } = await next;
      if (id !== reading) return;
      if (part + 1 < parts) {
        next = api.speak(text, language, part + 1);
        next.catch(() => {}); // a stopped reading leaves it unread
      }
      await play(audio);
      if (id !== reading || part + 1 >= parts) return;
    }
  } finally {
    if (id === reading) setPlaying(null);
  }
}
