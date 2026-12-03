"use client";
import { useRouter } from "next/navigation";

/** Símbolo clickeable: lleva al gráfico del activo. Es un span (no <a>) para poder usarse dentro de botones y filas clickeables. */
export default function SymbolLink({ symbol, label, tf, className = "" }: { symbol: string; label?: string; tf?: string; className?: string }) {
  const router = useRouter();
  const href = `/charts?symbol=${encodeURIComponent(symbol)}${tf ? `&tf=${tf}` : ""}`;
  return (
    <span
      role="link"
      tabIndex={0}
      title={`Ver gráfico de ${symbol}`}
      onClick={(e) => { e.stopPropagation(); router.push(href); }}
      onKeyDown={(e) => { if (e.key === "Enter") { e.stopPropagation(); router.push(href); } }}
      className={`cursor-pointer hover:text-lime-400 hover:underline underline-offset-2 ${className}`}
    >
      {label ?? symbol}
    </span>
  );
}
