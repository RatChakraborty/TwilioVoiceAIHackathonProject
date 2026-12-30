import { type ReactNode, useState } from "react";
import { canListen, type usePhone } from "./phone";

interface Props {
  phone: ReturnType<typeof usePhone>;
  who: (from: string) => string;
  quick?: string[];
  placeholder: string;
  hint: string;
  // Shown while nobody is on the line, such as the button that picks up.
  children?: ReactNode;
}

/** A phone on the page: what was said, a way to answer, and a way to hang up. */
export function PhoneBox({ phone, who, quick = [], placeholder, hint, children }: Props) {
  const [text, setText] = useState("");
  const live = phone.state === "on";
  const send = (words: string) => {
    phone.say(words);
    setText("");
  };
  return (
    <aside className="handset" aria-label="Your phone">
      <div className="handset-top">
        <strong>Your phone</strong>
        {live && (
          <button type="button" className="plain small" onClick={phone.mute} aria-pressed={phone.muted}>
            {phone.muted ? "Sound off" : "Sound on"}
          </button>
        )}
      </div>
      <div className="screen" aria-live="polite" ref={(el) => void el?.scrollTo(0, el.scrollHeight)}>
        {phone.said.length === 0 && <p className="quiet">{hint}</p>}
        {phone.said.map((line) => (
          <p
            key={line.id}
            className={`said ${line.from === "me" ? "me" : line.from === "en-US" ? "buyer" : "seller"}`}
          >
            <small>{who(line.from)}</small>
            {line.text}
          </p>
        ))}
      </div>
      {live ? (
        <>
          {quick.length > 0 && (
            <div className="quick">
              {quick.map((words) => (
                <button type="button" className="plain small" key={words} onClick={() => send(words)}>
                  {words}
                </button>
              ))}
            </div>
          )}
          <form
            className="copy"
            onSubmit={(e) => {
              e.preventDefault();
              send(text);
            }}
          >
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={placeholder}
              aria-label={placeholder}
            />
            <button type="submit">Send</button>
          </form>
          {canListen && (
            <button
              type="button"
              className={phone.listening ? "talk on" : "talk"}
              onClick={phone.listening ? phone.stopTalking : phone.talk}
            >
              {phone.listening ? "Listening, tap when done" : "Tap to talk"}
            </button>
          )}
          <button type="button" className="plain" onClick={phone.hangUp}>
            Hang up
          </button>
        </>
      ) : (
        children
      )}
    </aside>
  );
}
