import * as D from "@radix-ui/react-dialog";
import {
  X,
  ChevronRight,
  Microchip,
  AudioLines,
  Network,
  BookOpen,
} from "lucide-react";
import type { ReactNode } from "react";
export function Modal({
  title,
  close,
  children,
  wide = false,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <D.Root
      open
      onOpenChange={(v) => {
        if (!v) close();
      }}
    >
      <D.Portal>
        <D.Overlay className="overlay" />
        <D.Content
          aria-describedby={undefined}
          className={"dialog " + (wide ? "wide" : "")}
        >
          <header>
            <D.Title>{title}</D.Title>
            <D.Close className="icon" aria-label="关闭">
              <X />
            </D.Close>
          </header>
          {children}
        </D.Content>
      </D.Portal>
    </D.Root>
  );
}
export function CourseIcon({ id }: { id: string }) {
  const Icon =
    (
      { mcu: Microchip, dsp: AudioLines, ds: Network } as Record<
        string,
        typeof BookOpen
      >
    )[id] || BookOpen;
  return (
    <span className={"tile " + id}>
      <Icon />
    </span>
  );
}
export function Page({
  title,
  sub,
  action,
  children,
}: {
  title: string;
  sub: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="scroll">
      <section className="page">
        <header>
          <div>
            <h1>{title}</h1>
            <p>{sub}</p>
          </div>
          {action}
        </header>
        {children}
      </section>
    </div>
  );
}
export function Empty({ text }: { text: string }) {
  return <div className="empty">{text}</div>;
}
export function Next() {
  return <ChevronRight className="faint" />;
}
