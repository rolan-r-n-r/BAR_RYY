import { useMemo } from 'react';

/**
 * View-only container protection (repeating SVG watermark + non-selectable text).
 * Full-viewport visibility/focus privacy locking is enforced globally by PrivacyProvider.
 */
const ContentProtection = ({ children, enabled = true, watermarkText = '' }) => {
  const watermarkTileUrl = useMemo(() => {
    if (!watermarkText) return null;
    const safeLabel = watermarkText.replace(/[<>&"']/g, '');
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="260" height="160"><text x="130" y="85" text-anchor="middle" transform="rotate(-28 130 85)" fill="rgba(60,45,20,0.09)" font-family="monospace" font-size="13" font-weight="600">${safeLabel}</text></svg>`;
    return `url("data:image/svg+xml,${encodeURIComponent(svg)}")`;
  }, [watermarkText]);

  if (!enabled) {
    return children;
  }

  return (
    <div style={{ position: 'relative' }}>
      {/* Full-area tiled SVG watermark overlay */}
      {watermarkTileUrl && (
        <div
          aria-hidden="true"
          style={{
            position: 'absolute',
            inset: 0,
            pointerEvents: 'none',
            zIndex: 20,
            backgroundImage: watermarkTileUrl,
            backgroundRepeat: 'repeat',
          }}
        />
      )}

      {/* Main content */}
      <div
        style={{
          userSelect: 'none',
          WebkitUserSelect: 'none',
          MozUserSelect: 'none',
          msUserSelect: 'none',
        }}
      >
        {children}
      </div>
    </div>
  );
};

export default ContentProtection;
