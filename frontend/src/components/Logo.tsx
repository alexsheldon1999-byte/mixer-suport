// Brand: real PARI MIXER CUP mark, background removed → transparent PNG.
import logoUrl from "../assets/logo.png";

/** Full brand lockup. Height-driven via className (e.g. h-7 w-auto). */
export function BrandLogo({ className = "" }: { className?: string }) {
  return (
    <img
      src={logoUrl}
      alt="PARI MIXER CUP"
      draggable={false}
      className={"w-auto select-none " + className}
    />
  );
}

// Back-compat aliases (same asset).
export const BrandMark = BrandLogo;
export const LogoMark = BrandLogo;
export default BrandLogo;
