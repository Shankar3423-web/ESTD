import React, { useState, useEffect, useLayoutEffect, useRef } from 'react';
import { Cpu, Film, TrendingUp, Compass, Trophy, GraduationCap, Newspaper } from 'lucide-react';
import { getCategoryMeta } from '../../constants/taxonomy';
import { getTopicFallbackImage, optimizeImageUrl } from '../../api/estdApi';
import {
  isImageLoaded,
  isImageFailed,
  markImageLoaded,
  markImageFailed,
} from '../../utils/imageCache';

const CATEGORY_ICONS = {
  Tech: Cpu,
  Entertainment: Film,
  'Business & Finance': TrendingUp,
  Developments: Compass,
  Sports: Trophy,
  Education: GraduationCap,
};

const SIZE_WIDTHS = {
  hero: 720,
  card: 380,
  row: 320,
  thumb: 120,
  auto: 380,
};

/**
 * High-Performance Image Component with instant cached rendering, eager loading,
 * shared canonical URL caching, and fast automatic fallback.
 */
export default function ImageWithFallback({
  src,
  alt = 'ESTD News Image',
  className = '',
  category = 'Tech',
  subcategory = 'General',
  aspectRatio = '16/9',
  size = 'auto',
  priority = false,
  id,
  style,
}) {
  const imgRef = useRef(null);

  const catMeta = getCategoryMeta(category) || {};
  const accentColor = catMeta.color || '#00E5FF';
  const IconComponent = CATEGORY_ICONS[category] || Newspaper;

  const targetWidth = SIZE_WIDTHS[size] || 520;
  const rawSeed = id || alt || category;
  const fallbackPhoto = getTopicFallbackImage(category, subcategory, rawSeed);

  const primarySrc = optimizeImageUrl(src);
  const fallbackSrc = optimizeImageUrl(fallbackPhoto);
  const primaryKnownFailed = Boolean(primarySrc && isImageFailed(primarySrc));

  const [hasError, setHasError] = useState(false);
  const [attemptedFallback, setAttemptedFallback] = useState(() => primaryKnownFailed);

  const activeSrc =
    !attemptedFallback && primarySrc && !primaryKnownFailed ? primarySrc : fallbackSrc;

  const [isLoaded, setIsLoaded] = useState(() => isImageLoaded(activeSrc));

  // Reset fallback state only when primary source identity changes
  useEffect(() => {
    const failed = Boolean(primarySrc && isImageFailed(primarySrc));
    setHasError(false);
    setAttemptedFallback(failed);
  }, [primarySrc, category, subcategory]);

  // Synchronously detect already-cached or preloaded images so there is 0ms flash
  useLayoutEffect(() => {
    if (!activeSrc) return;
    if (
      isImageLoaded(activeSrc) ||
      (imgRef.current && imgRef.current.complete && imgRef.current.naturalWidth > 0)
    ) {
      markImageLoaded(activeSrc);
      setIsLoaded(true);
      return;
    }
    setIsLoaded(false);
  }, [activeSrc]);

  // Fast stall recovery: if an external publisher host hangs > 4s, switch cleanly to fast fallback
  useEffect(() => {
    if (isLoaded || hasError || !activeSrc || attemptedFallback || activeSrc === fallbackSrc) {
      return;
    }
    const timer = setTimeout(() => {
      if (imgRef.current && imgRef.current.complete && imgRef.current.naturalWidth > 0) {
        markImageLoaded(activeSrc);
        setIsLoaded(true);
        return;
      }
      if (fallbackSrc && activeSrc !== fallbackSrc) {
        markImageFailed(activeSrc);
        setAttemptedFallback(true);
      }
    }, 4000);
    return () => clearTimeout(timer);
  }, [activeSrc, isLoaded, hasError, attemptedFallback, fallbackSrc]);

  const handleImageLoad = () => {
    if (activeSrc) {
      markImageLoaded(activeSrc);
    }
    setIsLoaded(true);
  };

  const handleImageError = () => {
    if (activeSrc) {
      markImageFailed(activeSrc);
    }
    if (!attemptedFallback && fallbackSrc && activeSrc !== fallbackSrc) {
      setAttemptedFallback(true);
    } else {
      setHasError(true);
      setIsLoaded(true);
    }
  };

  // If both primary and fallback failed, show sleek editorial desk badge
  if (!activeSrc || (hasError && (attemptedFallback || activeSrc === fallbackSrc))) {
    return (
      <div
        className={`image-fallback-container ${className}`}
        style={{
          width: '100%',
          height: '100%',
          aspectRatio,
          background: `radial-gradient(circle at 50% 40%, ${accentColor}18 0%, #0d1017 80%)`,
          border: `1px solid ${accentColor}25`,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 10,
          color: '#94a3b8',
          fontSize: 12,
          padding: 16,
          textAlign: 'center',
          position: 'relative',
          overflow: 'hidden',
        }}
      >
        <div
          style={{
            width: 44,
            height: 44,
            borderRadius: '50%',
            background: `${accentColor}18`,
            border: `1px solid ${accentColor}44`,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: accentColor,
            boxShadow: `0 0 16px ${accentColor}22`,
          }}
        >
          <IconComponent size={22} />
        </div>
        <div>
          <span style={{ fontWeight: 600, color: '#e2e8f0', letterSpacing: '-0.01em' }}>
            {subcategory !== 'General' ? subcategory : category}
          </span>
          <span style={{ display: 'block', fontSize: 11, color: '#64748b', marginTop: 2 }}>
            ESTD News Intelligence
          </span>
        </div>
      </div>
    );
  }

  return (
    <div
      style={{
        position: 'relative',
        width: '100%',
        height: '100%',
        overflow: 'hidden',
        background: '#12141c',
      }}
    >
      <img
        ref={imgRef}
        src={activeSrc}
        alt={alt}
        width={targetWidth}
        height={Math.round((targetWidth * 9) / 16)}
        loading="eager"
        decoding={isLoaded ? 'sync' : 'async'}
        fetchPriority={priority ? 'high' : 'auto'}
        referrerPolicy="no-referrer"
        className={className}
        onLoad={handleImageLoad}
        onError={handleImageError}
        style={{
          width: '100%',
          height: '100%',
          aspectRatio,
          objectFit: 'cover',
          display: 'block',
          position: 'relative',
          zIndex: 2,
          opacity: 1,
          ...style,
        }}
      />
    </div>
  );
}
