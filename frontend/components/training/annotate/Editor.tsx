"use client";

import { useEffect, useEffectEvent, useReducer, useRef, useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronLeft, ChevronRight, Eye, EyeOff, Keyboard, Loader2, PanelRight, Redo2, ScanSearch, Undo2, X } from "lucide-react";
import { cn } from "cn";
import { api } from "@/lib/api";
import type { ImageLabels, LabelledImage, LabelShape, LabelsOverview, PlantOutline, TrainingImagesId } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { NeedsModel } from "../ModelFiles";
import { many, shortName, STATES } from "../states";
import { SELECT } from "../styles";
import { ClassList } from "./ClassList";
import { Help, LabelList, ToolBar, TOOLS } from "./EditorParts";
import { FindHow } from "./FindHow";
import type { Point } from "./geometry";
import { Saver, type SaveState } from "./saver";
import { bySureness, corners, draw, EMPTY, withId, type Shape } from "./shapes";
import { Stage, type Ask, type Tool } from "./Stage";
import type { useFind } from "./useFind";
import { usePicture, usePreload } from "./usePicture";

type Filter = "all" | "todo" | "check";
const FILTERS: [Filter, string][] = [
  ["all", "All images"],
  ["todo", "Not done"],
  ["check", "To check"],
];
const fits = (image: LabelledImage, filter: Filter) =>
  filter === "all" || (filter === "check" ? image.state === "check" : image.state !== "done");

const LEAST_SURE = 0.15; // weaker finds than that are not fetched; the slider hides those that are weaker than it says

/** What stays the same from one image to the next. */
interface Kept {
  tool: Tool;
  /** The class new labels get. */
  kind: string | null;
  /** The set of images that is shown. */
  view: string | null;
  filter: Filter;
}

/** One image on the whole screen, to label it. The labels are saved by themselves. */
export function Editor({
  images,
  overview,
  name,
  find,
  onOpen,
  onClose,
}: {
  images: TrainingImagesId;
  overview: LabelsOverview;
  name: string;
  find: ReturnType<typeof useFind>;
  onOpen: (name: string) => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [kept, setKept] = useState<Kept>(() => ({
    tool: "ai",
    kind: null,
    view: null,
    // who begins with what the AI marked goes on with that
    filter: overview.images.find((i) => i.name === name)?.state === "check" ? "check" : "all",
  }));
  const [round, setRound] = useState(0); // another one: the labels are read again
  const labels = useQuery({
    queryKey: ["training-label", images.where, images.source_id, images.group, name, round],
    queryFn: async () => ({ round, start: await api.getLabels(images, name) }),
    placeholderData: keepPreviousData, // the image before stays until this one is there
    staleTime: Infinity,
    gcTime: 0,
  });
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  const now = labels.data;
  return (
    <dialog
      ref={dialog}
      aria-label="Label editor"
      // closed by the browser, with the back gesture of a phone for instance
      onClose={(e) => e.currentTarget.open || onClose()}
      className="m-0 h-dvh max-h-none w-full max-w-none overflow-hidden bg-background pt-[env(safe-area-inset-top)] pr-[env(safe-area-inset-right)] pb-[env(safe-area-inset-bottom)] pl-[env(safe-area-inset-left)] text-foreground"
    >
      {labels.isError ? (
        <div className="flex h-full flex-col items-center justify-center gap-3 p-4 text-sm">
          <p className="text-problem">{labels.error.message}</p>
          <div className="flex gap-2">
            <Button onClick={() => labels.refetch()}>Try again</Button>
            <Button variant="outline" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      ) : now ? (
        <ImageEditor
          key={`${now.start.name} ${now.round}`}
          images={images}
          overview={overview}
          start={now.start}
          kept={kept}
          onKeep={(part) => setKept((k) => ({ ...k, ...part }))}
          find={find}
          onOpen={onOpen}
          onClose={onClose}
          onAgain={() => setRound((n) => n + 1)}
        />
      ) : (
        <div className="flex h-full items-center justify-center">
          <Loader2 className="animate-spin text-muted-foreground" />
        </div>
      )}
    </dialog>
  );
}

function ImageEditor({
  images,
  overview,
  start,
  kept,
  onKeep,
  find,
  onOpen,
  onClose,
  onAgain,
}: {
  images: TrainingImagesId;
  overview: LabelsOverview;
  start: ImageLabels;
  kept: Kept;
  onKeep: (part: Partial<Kept>) => void;
  find: ReturnType<typeof useFind>;
  onOpen: (name: string) => void;
  onClose: () => void;
  onAgain: () => void;
}) {
  const qc = useQueryClient();
  const { name } = start;
  const { size, classes, shown: views } = overview;
  const { tool, filter } = kept;
  const [{ shapes, past, future, selected }, act] = useReducer(draw, start, (s) => ({ ...EMPTY, shapes: s.shapes.map(withId) }));
  const [checked, setChecked] = useState(start.checked);
  const [outline, setOutline] = useState<Point[]>([]); // of the polygon that is being drawn
  const [hidden, setHidden] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [help, setHelp] = useState(false);
  const [panel, setPanel] = useState(false); // on a narrow screen: the panel at the side is open

  // ── saving ──
  const [saving, setSaving] = useState<SaveState>({ at: "saved" });
  const [saver] = useState(() => {
    let counted = start.shapes; // what the overview knows of this image
    return new Saver(images, name, start, {
      state: setSaving,
      saved: (labels) => {
        const was = counted;
        counted = labels.shapes;
        qc.setQueryData<LabelsOverview>(["training-labels", images.where, images.source_id, images.group], (o) => o && withState(o, was, labels));
      },
      merged: (both, added) => {
        act({ do: "merge", shapes: both });
        if (added) setNote(`${many(added, "label")} ${added === 1 ? "was" : "were"} added meanwhile, by the AI or by somebody else.`);
      },
    });
  });
  const pushed = useRef({ shapes, checked });
  const save = (now: { shapes: Shape[]; checked: boolean }) => {
    pushed.current = now;
    saver.push(now.shapes, now.checked);
  };
  useEffect(() => {
    if (pushed.current.shapes === shapes && pushed.current.checked === checked) return;
    pushed.current = { shapes, checked };
    saver.push(shapes, checked);
  }, [shapes, checked, saver]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (saver.pending) e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
      saver.flush().catch(() => {});
    };
  }, [saver]);

  // ── from image to image ──
  const all = overview.images;
  const at = all.findIndex((i) => i.name === name);
  const beside = (step: 1 | -1) => {
    for (let i = at + step; i >= 0 && i < all.length; i += step) if (fits(all[i], filter)) return all[i].name;
    return null;
  };
  const nextToDo = () => {
    for (let k = 1; k < all.length; k++) {
      const image = all[(at + k) % all.length];
      if (image.state !== "done" && fits(image, filter)) return image.name;
    }
    return null;
  };
  const [before, after, todo] = [beside(-1), beside(1), nextToDo()];
  async function leave(go: () => void) {
    if (outline.length > 2) return setNote("Finish the polygon first (Enter), or cancel it (Esc).");
    try {
      await saver.flush();
    } catch {
      return; // the bar at the top says why
    }
    go();
  }
  const open = (to: string | null) => to && leave(() => onOpen(to));
  const mark = (done: boolean) => {
    setChecked(done);
    save({ shapes, checked: done });
  };
  function doneAndNext() {
    if (outline.length > 2) return finishOutline();
    if (!checked) mark(true);
    leave(() => (todo ? onOpen(todo) : setNote(filter === "check" ? "Nothing is left to check." : "That was the last one: all images are done.")));
  }

  // ── what is seen ──
  const view = views.find((v) => v.name === kept.view) ?? views[0];
  const { picture, loading, failed } = usePicture(api.shownImageUrl(images, view, name));
  usePreload([...new Set([after, todo])].filter((n) => n !== null).map((n) => api.shownImageUrl(images, view, n)));

  // ── labels ──
  const kind = classes.find((c) => c.name === kept.kind)?.name ?? classes[0].name;
  const chosen = shapes.find((s) => s.id === selected);
  const add = (type: LabelShape["type"], points: Point[]) => {
    const shape = withId({ label: kind, type, points: corners(points, size), ai: false, score: null, more: {} });
    act({ do: "add", shape });
    setHidden(false);
    return shape.id;
  };
  function finishOutline() {
    if (outline.length > 2) add("polygon", outline);
    setOutline([]);
  }
  const chooseClass = (label: string) => {
    onKeep({ kind: label });
    if (chosen && chosen.label !== label) act({ do: "change", id: chosen.id, part: { label, ai: false } });
  };
  const chooseTool = (next: Tool) => {
    setOutline([]);
    setNote(null);
    onKeep({ tool: next });
  };
  const remove = (id: number) => {
    act({ do: "remove", id });
    if (last?.id === id) setLast(null);
  };
  const step = (what: "undo" | "redo") => {
    if (what === "undo" && outline.length) return setOutline(outline.slice(0, -1));
    setLast(null);
    act({ do: what });
  };

  // ── the outline of a plant, by AI ──
  const [asking, setAsking] = useState<Point[]>([]);
  const [part, setPart] = useState<"new" | "more" | "less">("new");
  /** The last plant that was clicked on: the label, the places, and the outlines it can have. */
  const [last, setLast] = useState<{ id: number; ask: Ask; answer: PlantOutline; at: number } | null>(null);
  const asked = useRef(0);
  async function onAsk(ask: Ask, how: "new" | "more" | "less") {
    const same = how === "new" ? null : last;
    const whole = same ? { points: [...same.ask.points, ...ask.points], box: same.ask.box } : ask;
    const place: Point = ask.box ? [(ask.box[0] + ask.box[2]) / 2, (ask.box[1] + ask.box[3]) / 2] : [ask.points[0][0], ask.points[0][1]];
    const number = ++asked.current;
    if (same) setLast({ ...same, ask: whole }); // for the next click, if it comes before the answer
    setNote(null);
    setAsking((now) => [...now, place]);
    try {
      const answer = await api.outlinePlant(images, { name, ...whole, set_name: view.name });
      const points = answer.outlines[answer.best];
      if (same && number !== asked.current) return; // another click has come since
      if (!points) return setNote("No plant was found there. Click on the middle of a leaf, or draw the outline by hand.");
      if (same) act({ do: "change", id: same.id, part: { points: corners(points, size), type: "polygon", ai: false } });
      setLast({ id: same?.id ?? add("polygon", points), ask: whole, answer, at: answer.best });
    } catch (err) {
      setNote(err instanceof Error ? err.message : "That did not work.");
    } finally {
      setAsking((now) => now.filter((p) => p !== place));
    }
  }
  const resize = (by: 1 | -1) => {
    const points = last?.answer.outlines[last.at + by];
    if (!last || !points) return;
    act({ do: "change", id: last.id, part: { points: corners(points, size) }, quiet: true });
    setLast({ ...last, at: last.at + by });
  };

  // ── all plants in the image, by AI ──
  const { settings } = find;
  const [finds, setFinds] = useState<Shape[]>(() => (start.checked ? [] : shapes.filter((s) => s.ai)));
  const sure = (next: Partial<typeof settings>) => {
    find.change(next);
    if (next.confidence === undefined || next.how) return; // it looks for something else: what was found before stays
    const now = bySureness(shapes, finds, settings.confidence, next.confidence);
    setFinds(now.finds);
    if (now.shapes.length !== shapes.length) act({ do: "set", shapes: now.shapes, quiet: true });
  };
  const look = useMutation({
    mutationFn: async () => {
      await saver.flush(); // it leaves out what is labelled already
      return api.findInImage(images, name, { ...settings, confidence: Math.min(LEAST_SURE, settings.confidence) });
    },
    onSuccess: (found) => {
      const fresh = found.map(withId);
      const good = fresh.filter((s) => (s.score ?? 1) >= settings.confidence);
      setFinds((old) => [...old.filter((f) => shapes.some((s) => s.id === f.id)), ...fresh]);
      if (good.length) act({ do: "set", shapes: [...shapes, ...good] });
      const weaker = fresh.length - good.length;
      setNote(
        good.length
          ? `The AI marked ${many(good.length, "plant")}. Delete what is wrong, then press Done.`
          : weaker
            ? `Nothing it is sure of. ${weaker} weaker ${weaker === 1 ? "find" : "finds"}: move the slider to the left to see ${weaker === 1 ? "it" : "them"}.`
            : "The AI found no other plant in this image.",
      );
    },
  });
  const canLook = !look.isPending && !checked && find.usable;

  // ── keys ──
  const onKey = useEffectEvent((e: KeyboardEvent) => {
    const target = e.target instanceof HTMLElement ? e.target : null;
    const key = e.key.toLowerCase();
    if (target?.matches("select, textarea, input:not([type=range], [type=checkbox])")) return;
    if (target?.matches("[type=range]") && /^(arrow|home|end|page)/.test(key)) return;
    if ((key === " " || key === "enter") && target?.closest("button, a, [role=checkbox]")) return; // it does what that says
    const tools = TOOLS.find((t) => t.key === key);
    const number = /^[1-9]$/.test(key) ? classes[Number(key) - 1] : undefined;
    if (e.ctrlKey || e.metaKey) {
      if (key === "y" || (key === "z" && e.shiftKey)) step("redo");
      else if (key === "z") step("undo");
      else return;
    } else if (e.altKey) return;
    else if (help) {
      if (key !== "escape" && key !== "?") return;
      setHelp(false);
    } else if (key === "?") setHelp(true);
    else if (key === "escape") {
      if (outline.length) setOutline([]);
      else if (panel) setPanel(false);
      else {
        act({ do: "select", id: null });
        setLast(null);
      }
      setNote(null);
    } else if (tools) chooseTool(tools.tool);
    else if (number) chooseClass(number.name);
    else if (key === " ") {
      if (!e.repeat) doneAndNext(); // a key that is held down must not finish image after image
    } else if (key === "enter") finishOutline();
    else if (key === "d" || key === "arrowright") open(after);
    else if (key === "a" || key === "arrowleft") open(before);
    else if (key === "s") {
      if (canLook) look.mutate();
    } else if (key === "t") onKeep({ view: views[(views.indexOf(view) + 1) % views.length].name });
    else if (key === "h") setHidden(!hidden);
    else if (key === "+" || key === "=") resize(1);
    else if (key === "-") resize(-1);
    else if (key === "backspace" && outline.length) setOutline(outline.slice(0, -1));
    else if (key === "delete" || key === "backspace") {
      if (selected !== null) remove(selected);
    } else return;
    e.preventDefault();
  });
  useEffect(() => {
    const listen = (e: KeyboardEvent) => onKey(e);
    window.addEventListener("keydown", listen);
    return () => window.removeEventListener("keydown", listen);
  }, []);

  const state = STATES[checked ? "done" : shapes.some((s) => s.ai) ? "check" : shapes.length ? "started" : "open"];
  return (
    <div
      className="relative flex h-full flex-col select-none"
      // after a click with the mouse a button lets go of the keyboard, or the space bar would press it again
      onClick={(e) => {
        if (e.detail > 0 && document.activeElement instanceof HTMLButtonElement) document.activeElement.blur();
      }}
    >
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-surface px-2 py-1.5 text-sm">
        <Button variant="ghost" size="icon" aria-label="Close the editor" title="Close the editor" onClick={() => leave(onClose)}>
          <X />
        </Button>
        <span className="font-medium">{shortName(name)}</span>
        <span className="text-xs text-muted-foreground tabular-nums">
          {at + 1} of {all.length}
        </span>
        <button
          type="button"
          aria-pressed={checked}
          title={checked ? "Click if this image is not done after all" : `${state.hint}. Click if it is done.`}
          onClick={() => mark(!checked)}
          className="flex items-center gap-1.5 rounded-full border border-border px-2 py-0.5 text-xs hover:bg-surface-2"
        >
          <span className="size-2.5 rounded-full" style={{ background: state.color }} /> {state.label}
        </button>
        <span aria-live="polite" className={cn("text-xs", saving.at === "failed" ? "text-problem" : "text-muted-foreground")}>
          {saving.at === "saving" ? "Saving…" : saving.at === "failed" ? `Not saved: ${saving.why}` : past.length || checked !== start.checked ? "Saved" : ""}
          {saving.at === "failed" && (
            <Button size="xs" variant="outline" className="ml-2" onClick={() => saver.flush().catch(() => {})}>
              Try again
            </Button>
          )}
        </span>
        <div className="ml-auto flex items-center gap-1">
          {views.length > 1 && (
            <select
              aria-label="What is shown"
              title="The same place in another band or map (T)"
              value={view.name}
              onChange={(e) => {
                onKeep({ view: e.target.value });
                e.currentTarget.blur();
              }}
              className={cn(SELECT, "max-w-40 py-1")}
            >
              {views.map((v) => (
                <option key={v.name} value={v.name}>
                  {v.title}
                </option>
              ))}
            </select>
          )}
          <Button variant="ghost" size="icon" aria-label="Undo" title="Undo (Ctrl + Z)" disabled={!past.length && !outline.length} onClick={() => step("undo")}>
            <Undo2 />
          </Button>
          <Button variant="ghost" size="icon" aria-label="Redo" title="Redo (Ctrl + Y)" disabled={!future.length} onClick={() => step("redo")}>
            <Redo2 />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            aria-pressed={hidden}
            aria-label={hidden ? "Show the labels" : "Hide the labels"}
            title={hidden ? "Show the labels (H)" : "Hide the labels (H)"}
            onClick={() => setHidden(!hidden)}
          >
            {hidden ? <EyeOff className="text-attention" /> : <Eye />}
          </Button>
          <Button variant="ghost" size="icon" aria-label="Keys" title="Keys (?)" onClick={() => setHelp(true)}>
            <Keyboard />
          </Button>
          <Button variant="ghost" size="icon" aria-label="Labels and AI" aria-expanded={panel} className="md:hidden" onClick={() => setPanel(!panel)}>
            <PanelRight />
          </Button>
        </div>
      </header>

      <div className="relative flex min-h-0 flex-1 flex-col-reverse md:flex-row">
        <ToolBar tool={tool} onChoose={chooseTool} />
        <div className="flex min-h-0 min-w-0 flex-1 flex-col">
          <div className="relative min-h-0 flex-1">
            <Stage
              picture={picture}
              size={size}
              shapes={shapes}
              selected={selected}
              classes={classes}
              checked={checked}
              hidden={hidden}
              tool={tool}
              part={part}
              ask={last?.ask ?? null}
              asking={asking}
              outline={outline}
              onOutline={setOutline}
              act={act}
              onNew={add}
              onAsk={onAsk}
            />
            {(loading || failed) && (
              <p className="pointer-events-none absolute inset-x-0 top-3 text-center text-xs text-white">
                {failed ? `This image is not in the folder ${view.name}.` : <Loader2 className="mx-auto animate-spin" size={18} />}
              </p>
            )}
          </div>
          <div aria-live="polite" className="flex min-h-10 flex-wrap items-center gap-x-3 gap-y-1 border-t border-border bg-surface px-3 py-1 text-xs">
            {note ? (
              <span className="flex min-w-0 flex-1 items-center gap-2 font-medium">
                {note}
                <Button variant="ghost" size="icon-xs" aria-label="Close this message" onClick={() => setNote(null)}>
                  <X />
                </Button>
              </span>
            ) : tool === "polygon" && outline.length > 0 ? (
              <>
                <span className="text-muted-foreground">Click on the first corner to finish.</span>
                <Button size="xs" disabled={outline.length < 3} onClick={finishOutline}>
                  Finish (Enter)
                </Button>
                <Button size="xs" variant="outline" onClick={() => setOutline(outline.slice(0, -1))}>
                  Last corner back
                </Button>
                <Button size="xs" variant="ghost" onClick={() => setOutline([])}>
                  Cancel (Esc)
                </Button>
              </>
            ) : tool === "ai" && last ? (
              <>
                <span className="text-muted-foreground">Outline</span>
                <Button size="xs" variant="outline" disabled={last.at === 0} onClick={() => resize(-1)}>
                  Smaller (−)
                </Button>
                <Button size="xs" variant="outline" disabled={last.at >= last.answer.outlines.length - 1} onClick={() => resize(1)}>
                  Larger (+)
                </Button>
                {last.answer.by === "sam" && (
                  <span role="group" aria-label="What the next click does" className="flex rounded-md border border-border p-0.5">
                    {(
                      [
                        ["new", "Next plant", "Click on the next plant"],
                        ["more", "+ Belongs to it", "Shift + click"],
                        ["less", "− Does not", "Right-click"],
                      ] as const
                    ).map(([id, label, title]) => (
                      <button
                        key={id}
                        type="button"
                        aria-pressed={part === id}
                        title={title}
                        onClick={() => setPart(id)}
                        className={cn("rounded px-2 py-0.5", part === id ? "bg-brand text-primary-foreground" : "text-muted-foreground")}
                      >
                        {label}
                      </button>
                    ))}
                  </span>
                )}
              </>
            ) : (
              <span className="text-muted-foreground">{TOOLS.find((t) => t.tool === tool)?.hint}</span>
            )}
          </div>
        </div>
        <aside
          className={cn(
            "overflow-y-auto overscroll-contain border-border bg-surface p-3 md:static md:block md:max-h-none md:w-72 md:shrink-0 md:border-l",
            panel ? "absolute inset-x-0 bottom-0 z-10 max-h-[75%] border-t shadow-lg" : "hidden",
          )}
        >
          <div className="space-y-5">
            <section className="space-y-1.5">
              <h2 className="text-xs font-semibold text-muted-foreground">Class of new labels</h2>
              <ClassList
                images={images}
                classes={classes}
                active={kind}
                onChoose={chooseClass}
                before={() => saver.flush()}
                onChanged={(now) => {
                  qc.setQueryData(["training-labels", images.where, images.source_id, images.group], now);
                  onAgain(); // the labels may have another name now
                }}
              />
            </section>
            <section className="space-y-1.5">
              <h2 className="text-xs font-semibold text-muted-foreground">Labels in this image ({shapes.length})</h2>
              {shapes.length === 0 && (
                <p className="text-xs text-muted-foreground">
                  None. If there are no weeds in this image, press Done as well: the AI learns from that too.
                </p>
              )}
              <LabelList
                shapes={shapes}
                classes={classes}
                selected={selected}
                checked={checked}
                onSelect={(id) => act({ do: "select", id: id === selected ? null : id })}
                onRemove={remove}
              />
              {start.others > 0 && (
                <p className="text-xs text-muted-foreground">
                  {start.others} more of a kind that is not shown here, such as circles or lines. They stay in the file.
                </p>
              )}
            </section>
            <section className="space-y-2">
              <h2 className="text-xs font-semibold text-muted-foreground">AI for this image</h2>
              <NeedsModel id="sam">“AI click” goes by colour for now. For exact outlines it needs an AI model that is not on this computer yet.</NeedsModel>
              <FindHow find={{ ...find, change: sure }} classes={classes} onGo={() => canLook && look.mutate()} />
              <Button className="w-full" variant="outline" disabled={!canLook} onClick={() => look.mutate()}>
                {look.isPending ? <Loader2 className="animate-spin" /> : <ScanSearch />} Find {settings.how === "typed" ? "it" : "weeds"} here (S)
              </Button>
              {look.isPending && (
                <p className="text-xs text-muted-foreground">
                  {settings.how === "typed" && find.typed.boxes
                    ? "It reads the image part by part. This can take a minute, the first time longer."
                    : "The first time takes up to half a minute."}
                </p>
              )}
              {checked && <p className="text-xs text-muted-foreground">This image is done. Click on “Done” at the top to change that first.</p>}
              {look.error && <p className="text-xs text-problem">{look.error.message}</p>}
            </section>
          </div>
        </aside>
        {help && <Help onClose={() => setHelp(false)} />}
      </div>

      <footer className="flex items-center gap-2 border-t border-border bg-surface px-2 py-1.5">
        <Button variant="outline" size="lg" disabled={!before} title="Previous image (A)" onClick={() => open(before)}>
          <ChevronLeft /> <span className="max-sm:sr-only">Previous</span>
        </Button>
        <select
          aria-label="Which images to go through"
          value={filter}
          onChange={(e) => {
            onKeep({ filter: e.target.value as Filter });
            e.currentTarget.blur();
          }}
          className={cn(SELECT, "min-w-0 py-1.5 max-sm:w-24")}
        >
          {FILTERS.map(([id, label]) => (
            <option key={id} value={id}>
              {label} ({all.filter((i) => fits(i, id)).length})
            </option>
          ))}
        </select>
        <div className="ml-auto flex items-center gap-2">
          <Button size="lg" title="Done, and on to the next image that is not (Space)" onClick={doneAndNext}>
            <Check /> Done, next
          </Button>
          <Button variant="outline" size="lg" disabled={!after} title="Next image (D)" onClick={() => open(after)}>
            <span className="max-sm:sr-only">Next</span> <ChevronRight />
          </Button>
        </div>
      </footer>
    </div>
  );
}

/** The overview with how far this image is now. `was`: the labels it had. */
function withState(overview: LabelsOverview, was: LabelShape[], { name, state, shapes }: ImageLabels): LabelsOverview {
  const images = overview.images.map((i) => (i.name === name ? { ...i, state, shapes: shapes.length } : i));
  const counts = { open: 0, started: 0, check: 0, done: 0 };
  for (const image of images) counts[image.state]++;
  const of = (labels: LabelShape[], kind: string) => labels.filter((s) => s.label === kind).length;
  const classes = overview.classes.map((c) => ({ ...c, shapes: c.shapes + of(shapes, c.name) - of(was, c.name) }));
  return { ...overview, started: true, images, counts, classes };
}
