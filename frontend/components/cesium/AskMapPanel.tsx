"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { BookOpen, Bot, Loader2, MapPin, Send, X } from "lucide-react";
import { api } from "@/lib/api";
import { responderLabel } from "@/lib/assistant";
import { Markdown } from "@/lib/markdown";
import { useDigitalTwinStore } from "@/lib/digitalTwinStore";
import type { AskResponse, MapPlace } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PLACE_COLOR, placeTextColor } from "./PlaceLayer";

const SUGGESTIONS = [
  "Where should I scout first?",
  "Where are the problem areas?",
  "Where are the weed candidates?",
  "Show the ground targets",
  "How is my field doing?",
];

/** After this long the wait note says the local AI model is still working. */
const SLOW_MS = 15_000;

/** Below Tailwind's sm breakpoint the panel is a sheet over the lower half of the map. */
export const isPhoneLayout = () => window.matchMedia("(max-width: 639.98px)").matches;
/** Below lg the panel covers the middle of the map, where a picked place is shown. */
const coversMapCentre = () => window.matchMedia("(max-width: 1023.98px)").matches;

/** A place's number in the pin's colours (the pins are drawn by PlaceLayer). */
function PlaceNumber({ place, focused = false }: { place: MapPlace; focused?: boolean }) {
  return (
    <span
      className={`inline-flex h-5 min-w-5 shrink-0 items-center justify-center rounded-full px-1 text-[11px] font-bold leading-none ${
        focused ? "ring-2 ring-yellow-400" : "ring-1 ring-black/10"
      }`}
      style={{ backgroundColor: PLACE_COLOR[place.kind], color: placeTextColor(place.kind) }}
    >
      {place.n}
    </span>
  );
}

export interface AskMapPanelProps {
  surveyId: string;
  surveyName?: string;
  open: boolean;
  /** Hides the panel; the chat and the pins stay until Clear. */
  onClose: () => void;
}

/** Ask AI on the field map: the Ask AI chat about this flight, where every
 * place an answer talks about gets a numbered pin (PlaceLayer). The backend
 * picks the places from what the flight measured (map_places.py), so a pin
 * never lands where nothing was found. Mounted per flight (key = survey id):
 * the pins leave the map with it. */
export function AskMapPanel({ surveyId, surveyName, open, onClose }: AskMapPanelProps) {
  const setAiPlaces = useDigitalTwinStore((s) => s.setAiPlaces);
  const requestCamera = useDigitalTwinStore((s) => s.requestCamera);
  const aiFocus = useDigitalTwinStore((s) => s.aiFocus);

  const [history, setHistory] = useState<AskResponse[]>([]);
  /** The answer whose places are the pins on the map. */
  const [shown, setShown] = useState<AskResponse | null>(null);
  const [question, setQuestion] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);
  const lastTurnRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // An answer that arrives after the panel is gone (another flight was chosen)
  // must not pin its places on that flight's map.
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      setAiPlaces([]);
    };
  }, [setAiPlaces]);

  const ask = useMutation({
    mutationFn: (q: string) => api.askAssistant(surveyId, q, true),
    onSuccess: (res) => {
      if (!alive.current) return;
      setHistory((h) => [...h, res]);
      // an answer without places leaves the last answer's pins on the map
      if (res.places?.length) {
        setShown(res);
        setAiPlaces(res.places);
      }
    },
  });

  // the clock for the "still waiting" note (no clock reads while rendering)
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (!ask.isPending) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [ask.isPending]);
  const slow = ask.isPending && now - ask.submittedAt >= SLOW_MS;

  // while waiting, down to the wait note; a new answer from its question, not its sources
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const last = lastTurnRef.current;
    el.scrollTop = ask.isPending || !last ? el.scrollHeight : last.offsetTop - 12;
  }, [history.length, ask.isPending, slow]);

  useEffect(() => {
    if (!open) return undefined;
    // on a phone the keyboard would cover the map as soon as the panel opens
    if (!isPhoneLayout()) inputRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  function send(q: string) {
    const text = q.trim();
    if (!text || ask.isPending) return;
    ask.mutate(text);
    setQuestion("");
  }

  function showTurn(turn: AskResponse) {
    setShown(turn);
    setAiPlaces(turn.places ?? []);
  }

  function focusPlace(turn: AskResponse, place: MapPlace) {
    setShown(turn);
    setAiPlaces(turn.places ?? [], place.n);
    requestCamera({ kind: "point", lat: place.lat, lon: place.lon });
    // the map shows the place in its middle: on a phone or tablet the panel is over it
    if (coversMapCentre()) onClose();
  }

  function clear() {
    setHistory([]);
    setShown(null);
    setAiPlaces([]);
    ask.reset();
  }

  const isFocused = (turn: AskResponse, n: number) => turn === shown && aiFocus === n;

  return (
    <section
      aria-label="Ask AI about this flight"
      className={`pointer-events-auto absolute inset-x-2 bottom-12 z-30 mb-[env(safe-area-inset-bottom)] flex h-[min(60dvh,520px)] flex-col overflow-hidden rounded-xl border border-border bg-surface/95 shadow-xl backdrop-blur sm:inset-x-auto sm:left-4 sm:top-20 sm:bottom-auto sm:mb-0 sm:ml-[env(safe-area-inset-left)] sm:h-[min(620px,calc(100dvh-10rem))] sm:w-[380px] ${
        open ? "" : "hidden"
      }`}
    >
      <header className="flex items-center gap-2 border-b border-border px-3 py-2">
        <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-brand/10 text-brand">
          <Bot size={15} />
        </div>
        <div className="min-w-0 flex-1">
          <div className="text-sm font-semibold leading-tight">Ask AI</div>
          <div className="truncate text-[11px] text-muted-foreground">
            {surveyName ? `About this flight: ${surveyName}` : "About this flight"}
          </div>
        </div>
        {history.length > 0 && (
          <Button
            variant="ghost"
            size="xs"
            onClick={clear}
            disabled={ask.isPending}
            title="Start over: removes the chat and its pins"
          >
            Clear
          </Button>
        )}
        <Button variant="ghost" size="icon-sm" onClick={onClose} aria-label="Close" title="Close (the pins stay on the map)">
          <X />
        </Button>
      </header>

      <div ref={scrollRef} className="relative flex-1 space-y-3 overflow-y-auto px-3 py-3">
        {history.length === 0 && !ask.isPending && (
          <div className="space-y-2.5">
            <p className="text-xs text-muted-foreground">
              Ask about this flight in your own words. When an answer talks about a place — a problem area, a weed
              patch, a ground target — it gets a numbered pin on the map. Tap a number to go there.
            </p>
            <p className="text-[11px] text-muted-foreground">
              Pins go only where this flight measured something, so the AI cannot make up a place. It explains what
              the drone measured; it cannot see disease or tell weed species apart.
            </p>
            <div className="flex flex-wrap gap-1.5">
              {SUGGESTIONS.map((s) => (
                <Button
                  key={s}
                  variant="outline"
                  size="sm"
                  className="h-auto min-h-7 max-w-full whitespace-normal rounded-full py-1 text-left"
                  onClick={() => send(s)}
                >
                  {s}
                </Button>
              ))}
            </div>
          </div>
        )}

        {history.map((turn, i) => {
          const places = turn.places ?? [];
          const onMap = turn === shown;
          return (
            <div key={i} ref={i === history.length - 1 ? lastTurnRef : undefined} className="space-y-1.5">
              <div className="ml-auto w-fit max-w-[85%] rounded-lg rounded-br-sm bg-brand px-3 py-2 text-sm text-white">
                {turn.question}
              </div>
              <div className="mr-auto w-fit max-w-[95%] rounded-lg rounded-bl-sm border border-border bg-surface px-3 py-2 text-sm">
                <Markdown
                  text={turn.answer}
                  renderTag={(n, key) => {
                    const place = places.find((p) => p.n === n);
                    if (!place) return <span key={key}>[P{n}]</span>;
                    return (
                      <button
                        key={key}
                        type="button"
                        onClick={() => focusPlace(turn, place)}
                        className="mx-0.5 inline-flex align-text-bottom"
                        title={`${place.label}: show it on the map`}
                        aria-label={`Place ${n}: ${place.label}. Show it on the map`}
                      >
                        <PlaceNumber place={place} focused={isFocused(turn, n)} />
                      </button>
                    );
                  }}
                />
                {places.length > 0 && (
                  <div className="mt-2 border-t border-border pt-1.5">
                    <div className="flex items-center justify-between gap-2 text-[11px] font-medium text-muted-foreground">
                      <span className="flex items-center gap-1">
                        <MapPin size={11} /> {onMap ? "On the map" : "Places"}
                      </span>
                      {!onMap && (
                        <button type="button" onClick={() => showTurn(turn)} className="text-brand hover:underline">
                          Show these on the map
                        </button>
                      )}
                    </div>
                    <ul className="mt-1 space-y-0.5">
                      {places.map((p) => (
                        <li key={p.n}>
                          <button
                            type="button"
                            onClick={() => focusPlace(turn, p)}
                            className={`flex w-full items-start gap-2 rounded-md px-1.5 py-1 text-left hover:bg-surface-2 ${
                              isFocused(turn, p.n) ? "bg-surface-2" : ""
                            }`}
                          >
                            <PlaceNumber place={p} focused={isFocused(turn, p.n)} />
                            <span className="min-w-0">
                              <span className="block text-xs font-medium leading-snug">{p.label}</span>
                              <span className="block text-[11px] leading-snug text-muted-foreground">{p.detail}</span>
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {(turn.sources?.length ?? 0) > 0 && (
                  <div className="mt-2 space-y-0.5 border-t border-border pt-1.5 text-[11px] text-muted-foreground">
                    <div className="flex items-center gap-1 font-medium">
                      <BookOpen size={11} /> Sources
                    </div>
                    {turn.sources.map((s, j) => (
                      <div key={j} title={s.snippet}>
                        {s.title} — {s.section}
                      </div>
                    ))}
                  </div>
                )}
                <div className="mt-1.5 text-[10px] text-muted-foreground">{responderLabel(turn.responder)}</div>
              </div>
            </div>
          );
        })}

        {ask.isPending && (
          <div className="space-y-1">
            <div className="mr-auto flex w-fit items-center gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-sm text-muted-foreground">
              <Loader2 size={14} className="animate-spin" /> {slow ? "Still waiting for the local AI model…" : "Thinking…"}
            </div>
            {slow && (
              <p className="text-[11px] text-muted-foreground">
                A local model can take a minute or more on a busy computer. If it does not answer in time, the built-in
                answer comes instead.
              </p>
            )}
          </div>
        )}
        {ask.isError && <div className="text-sm text-problem">{(ask.error as Error).message}</div>}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          send(question);
        }}
        className="flex items-center gap-2 border-t border-border p-2"
      >
        <Input
          ref={inputRef}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask about this flight…"
          aria-label="Your question"
          className="flex-1"
        />
        <Button type="submit" size="icon-lg" disabled={ask.isPending || !question.trim()} aria-label="Send">
          <Send />
        </Button>
      </form>
    </section>
  );
}
