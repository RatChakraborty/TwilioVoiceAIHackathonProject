import { useCallback, useEffect, useRef, useState } from "react";
import { type Found, type Item, type Place, type Request, socketUrl } from "./api";

interface Recognizer {
  lang: string;
  interimResults: boolean;
  start(): void;
  stop(): void;
  abort(): void;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onend: (() => void) | null;
}
type RecognizerClass = new () => Recognizer;

const Recognition: RecognizerClass | undefined =
  (window as unknown as Record<string, RecognizerClass>).SpeechRecognition ??
  (window as unknown as Record<string, RecognizerClass>).webkitSpeechRecognition;

export const canListen = Boolean(Recognition);
export interface Said {
  id: number;
  from: "me" | "en-US" | "en-GB";
  text: string;
}

/** What a caller is hearing about, to show beside the call. */
export interface Heard {
  found?: Found & { heard: Partial<Request> };
  places?: Place[];
  items?: Item[];
}

function voiceFor(lang: string) {
  const voices = speechSynthesis.getVoices();
  return voices.find((v) => v.lang.replace("_", "-") === lang) ?? null;
}

/**
 * A phone in the browser. It speaks the same messages as a Twilio call, so the server cannot tell
 * the difference: text to speak comes in, playback reports and the person's words go out.
 */
export function usePhone(ticket: string) {
  const socket = useRef<WebSocket | null>(null);
  const recognizer = useRef<Recognizer | null>(null);
  const playing = useRef(0);
  const timer = useRef(0);
  const mutedRef = useRef(false);
  const [state, setState] = useState<"idle" | "on" | "ended">("idle");
  const [said, setSaid] = useState<Said[]>([]);
  const [listening, setListening] = useState(false);
  const [muted, setMuted] = useState(false);
  // The private page for what was said on this call.
  const [page, setPage] = useState("");
  const [heard, setHeard] = useState<Heard | null>(null);

  const send = useCallback((message: object) => {
    if (socket.current?.readyState === WebSocket.OPEN) socket.current.send(JSON.stringify(message));
  }, []);
  const note = useCallback((from: Said["from"], text: string) => {
    setSaid((all) => [...all, { id: all.length, from, text }]);
  }, []);
  const quiet = useCallback(() => {
    playing.current += 1;
    clearTimeout(timer.current);
    if ("speechSynthesis" in window) speechSynthesis.cancel();
  }, []);

  const speak = useCallback(
    (text: string, lang: string) => {
      quiet();
      const id = playing.current;
      const report = (value: "on" | "off") => {
        if (id === playing.current) send({ type: "info", name: "agentSpeaking", value });
      };
      const readingTime = 500 + text.length * 55;
      const voice = "speechSynthesis" in window ? voiceFor(lang) : null;
      report("on");
      if (mutedRef.current || !voice) {
        timer.current = window.setTimeout(() => report("off"), readingTime);
        return;
      }
      const speech = new SpeechSynthesisUtterance(text);
      speech.lang = lang;
      speech.voice = voice;
      speech.rate = 1.08;
      speech.onend = () => report("off");
      speechSynthesis.speak(speech);
      // Some browsers never fire onend.
      timer.current = window.setTimeout(() => report("off"), readingTime * 2 + 2000);
    },
    [quiet, send],
  );

  const hangUp = useCallback(() => {
    quiet();
    recognizer.current?.abort();
    socket.current?.close();
  }, [quiet]);

  const dial = useCallback(() => {
    setSaid([]);
    setHeard(null);
    const line = new WebSocket(socketUrl("/relay"));
    socket.current = line;
    line.onopen = () => {
      setState("on");
      send({ type: "setup", customParameters: { ticket } });
    };
    line.onmessage = (event) => {
      const message = JSON.parse(event.data);
      if (message.type === "text") {
        note(message.lang, message.token);
        speak(message.token, message.lang);
      } else if (message.type === "page") setPage(message.token);
      else if (message.type === "found") setHeard(message);
      else if (message.type === "end") line.close();
    };
    line.onclose = () => {
      if (socket.current !== line) return;
      setState("ended");
    };
  }, [note, send, speak, ticket]);

  const say = useCallback(
    (text: string) => {
      if (!text.trim()) return;
      quiet();
      send({ type: "interrupt" });
      note("me", text.trim());
      send({ type: "prompt", voicePrompt: text.trim(), last: true });
    },
    [note, quiet, send],
  );

  /** Hold to talk, so the microphone never hears the agents. */
  const talk = useCallback(() => {
    if (!Recognition || listening) return;
    quiet();
    send({ type: "interrupt" });
    const mic = new Recognition();
    recognizer.current = mic;
    mic.lang = "en-US";
    mic.interimResults = false;
    let words = "";
    mic.onresult = (event) => {
      words = Array.from(event.results, (r) => r[0].transcript).join(" ");
    };
    mic.onend = () => {
      setListening(false);
      say(words);
    };
    setListening(true);
    mic.start();
  }, [listening, quiet, say, send]);

  const mute = useCallback(() => {
    mutedRef.current = !mutedRef.current;
    setMuted(mutedRef.current);
    if (mutedRef.current && "speechSynthesis" in window && speechSynthesis.speaking) {
      quiet();
      send({ type: "info", name: "agentSpeaking", value: "off" });
    }
  }, [quiet, send]);

  useEffect(() => {
    if ("speechSynthesis" in window) speechSynthesis.getVoices();
    return hangUp;
  }, [hangUp]);

  return {
    state,
    said,
    listening,
    muted,
    page,
    heard,
    dial,
    hangUp,
    say,
    talk,
    mute,
    stopTalking: () => recognizer.current?.stop(),
  };
}
