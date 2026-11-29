"use client";
import Link from "next/link";

interface Tab {
  id: string;
  label: string;
  href: string;
}

export default function SubNav({ tabs, current }: { tabs: Tab[]; current: string }) {
  return (
    <div className="flex gap-0.5 mb-4 border-b border-zinc-900 pb-0">
      {tabs.map((t) => (
        <Link key={t.id} href={t.href}
          className={`px-3 py-1.5 text-[11px] uppercase tracking-[0.12em] transition-colors border-b-2 -mb-px ${
            current === t.id
              ? "text-lime-400 border-lime-500"
              : "text-zinc-500 border-transparent hover:text-zinc-300"
          }`}>
          {t.label}
        </Link>
      ))}
    </div>
  );
}
