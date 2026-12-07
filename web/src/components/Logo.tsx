import { useId } from "react";

/** Vision's mark: a segmented iris with a pupil, in the accent gradient (same as the app icon). */
export default function Logo({ className = "" }: { className?: string }) {
  const grad = `logo-${useId().replace(/:/g, "")}`; // one gradient per logo: a hidden logo's would not paint
  return (
    <svg className={`logo ${className}`} viewBox="0 0 24 24" aria-hidden="true">
      <defs>
        <linearGradient id={grad} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" style={{ stopColor: "var(--a1)" }} />
          <stop offset="1" style={{ stopColor: "var(--a2)" }} />
        </linearGradient>
      </defs>
      <circle cx="12" cy="12" r="8.6" fill="none" stroke={`url(#${grad})`} strokeWidth="2.4" strokeDasharray="40 4 6 4"
        transform="rotate(-60 12 12)" />
      <circle cx="12" cy="12" r="3.4" fill={`url(#${grad})`} />
      <circle cx="10.9" cy="10.9" r="1" fill="#fff" opacity=".85" />
    </svg>
  );
}
