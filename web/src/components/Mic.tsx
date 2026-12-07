import { useRef, useState } from "react";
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

  const start = async () => {
    setError("");
    try {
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

  const label = { idle: <Icon name="mic" />, recording: <Icon name="stop" />, reading: "…" }[state];
  const title = { idle: "Talk (click, speak, click again)", recording: "Stop and send", reading: "Reading your voice…" }[state];
  return (
    <span className="mic">
      <button className={`btn mic-btn ${state}`} title={error || title} disabled={disabled || state === "reading"}
        onClick={() => (state === "recording" ? recorder.current?.stop() : start())}>
        {label}
      </button>
      {error && <span className="error-text small">{error}</span>}
    </span>
  );
}

/** Play a short spoken version of an answer (Piper voice, made on the PC). */
export async function speak(text: string, language: string): Promise<void> {
  const url = URL.createObjectURL(await api.speak(text, language));
  const audio = new Audio(url);
  audio.onended = () => URL.revokeObjectURL(url);
  await audio.play();
}
