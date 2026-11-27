import { useEffect, useState } from "react";
import { currentMode, setMode, ThemeMode } from "../theme/bosch";

const BASE = import.meta.env.BASE_URL.replace(/\/+$/, "");

/** Resolves true when an optional brand asset exists and is an image. */
function assetExists(path: string): Promise<boolean> {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => resolve(img.naturalWidth > 0 || path.endsWith(".svg"));
    img.onerror = () => resolve(false);
    img.src = path;
  });
}

interface Props {
  product: string;
  context?: string;
  user?: string;
  onHome: () => void;
}

/**
 * Bosch application header: supergraphic stripe, then a white bar with the
 * logo, the product name and a few quiet controls, closed by a black rule.
 * The logo and the stripe use the official files from /brand/ when present.
 */
export default function BoschHeader({ product, context, user, onHome }: Props) {
  const [mode, setModeState] = useState<ThemeMode>(currentMode());
  const [logo, setLogo] = useState<string | null>(null);
  const [stripe, setStripe] = useState<string | null>(null);

  useEffect(() => {
    const logoPath = `${BASE}/brand/logo.svg`;
    const stripePath = `${BASE}/brand/supergraphic.svg`;
    assetExists(logoPath).then((ok) => ok && setLogo(logoPath));
    assetExists(stripePath).then((ok) => ok && setStripe(stripePath));
  }, []);

  const toggle = () => {
    const next: ThemeMode = mode === "dark" ? "light" : "dark";
    setMode(next);
    setModeState(next);
  };

  return (
    <header id="app-header">
      <div className="bosch-stripe" style={stripe ? { backgroundImage: `url(${stripe})` } : undefined} />
      <div className="bosch-bar">
        {logo && <img className="bosch-logo" src={logo} alt="Bosch" />}
        {logo && <span className="bosch-divider" />}
        <a
          className="bosch-product"
          href={`${BASE}/`}
          onClick={(e) => {
            e.preventDefault();
            onHome();
          }}
        >
          {product}
        </a>
        {context && <span className="bosch-divider" />}
        {context && <span className="bosch-context">{context}</span>}
        <span className="bosch-spacer" />
        <button type="button" className="bosch-quiet" onClick={toggle}>
          {mode === "dark" ? "Light theme" : "Dark theme"}
        </button>
        {user && <span className="bosch-user">{user}</span>}
      </div>
    </header>
  );
}
