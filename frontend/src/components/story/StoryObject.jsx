import React, { useState, useEffect, useLayoutEffect, useRef } from 'react';
import { useParams, useNavigate, useLocation } from 'react-router-dom';
import {
  ArrowLeft,
  Bookmark,
  Share2,
  FileText,
  ExternalLink,
  ChevronLeft,
  ChevronRight,
  ShieldCheck,
  Check,
  Video,
  Clock,
  Volume2,
  VolumeX,
  Sparkles,
  Layers,
  Flame,
  Zap,
  CheckCircle2,
  ArrowUp,
  ArrowRight,
  Hash,
  Play,
  Calendar,
  BookOpen,
  TrendingUp,
  List,
  Quote,
} from 'lucide-react';
import ImageWithFallback from '../common/ImageWithFallback';
import VideoModalPlayer from './VideoModalPlayer';
import ErrorState from '../common/ErrorState';
import FlashBiteModal from './FlashBiteModal';
import { formatCleanHeadline } from '../../utils/flashBitesUtils';
import {
  fetchStoryById,
  fetchStories,
  fetchStoryVideos,
  getCachedStoryVideos,
  toggleStoryLike,
  fetchStoryLikes,
  parseStructuredArticleContent,
  getCachedStoryById,
  getCachedStories,
} from '../../api/estdApi';
import { getCategoryMeta, slugify } from '../../constants/taxonomy';
import { trackArticleRead } from '../../utils/readingHistory';

const PERSPECTIVE_ROLE_STYLES = {
  official: {
    label: 'Official',
    color: '#22D3EE',
    bg: 'rgba(34, 211, 238, 0.14)',
    border: 'rgba(34, 211, 238, 0.45)',
    thumbBorder: 'rgba(239, 68, 68, 0.65)',
  },
  broadcast: {
    label: 'Broadcast',
    color: '#C084FC',
    bg: 'rgba(168, 85, 247, 0.16)',
    border: 'rgba(168, 85, 247, 0.45)',
    thumbBorder: 'rgba(34, 197, 94, 0.6)',
  },
  analysis: {
    label: 'Analysis',
    color: '#FBBF24',
    bg: 'rgba(251, 191, 36, 0.14)',
    border: 'rgba(251, 191, 36, 0.45)',
    thumbBorder: 'rgba(56, 189, 248, 0.6)',
  },
  creator: {
    label: 'Creator',
    color: '#A78BFA',
    bg: 'rgba(139, 92, 246, 0.16)',
    border: 'rgba(139, 92, 246, 0.45)',
    thumbBorder: 'rgba(168, 85, 247, 0.6)',
  },
  fan: {
    label: 'Fan Pulse',
    color: '#34D399',
    bg: 'rgba(16, 185, 129, 0.14)',
    border: 'rgba(16, 185, 129, 0.45)',
    thumbBorder: 'rgba(16, 185, 129, 0.6)',
  },
};

export default function StoryObject({
  savedStories = [],
  onToggleSave,
  watchLaterStories = [],
  onToggleWatchLater,
}) {
  const { storyId } = useParams();
  const navigate = useNavigate();
  const location = useLocation();

  // Instant 0ms render from router state or memory cache
  const locationStory = location.state?.story;
  const initialStory =
    locationStory && String(locationStory.id) === String(storyId)
      ? locationStory
      : getCachedStoryById(storyId);

  const [story, setStory] = useState(initialStory || null);
  const initialVideos =
    getCachedStoryVideos(storyId) ||
    (initialStory?.videoRail?.length ? initialStory.videoRail : []);
  const [sidebarVideos, setSidebarVideos] = useState(initialVideos);
  const [isLoadingVideos, setIsLoadingVideos] = useState(initialVideos.length === 0);
  const [loading, setLoading] = useState(!initialStory);
  const [isHydratingFull, setIsHydratingFull] = useState(false);
  const [hydrationError, setHydrationError] = useState(null);
  const [error, setError] = useState(null);
  const [copied, setCopied] = useState(false);
  const [allStories, setAllStories] = useState(() => getCachedStories({ limit: 60 }) || []);

  // Video Modal State
  const [modalVideoIndex, setModalVideoIndex] = useState(0);
  const [isModalOpen, setIsModalOpen] = useState(false);

  // 60-Second Flash Bite Modal State
  const [isFlashModalOpen, setIsFlashModalOpen] = useState(false);

  // Interactive Likes State
  const [likesCount, setLikesCount] = useState(initialStory?.likesCount || 0);
  const [hasLiked, setHasLiked] = useState(false);
  const [isLiking, setIsLiking] = useState(false);

  // Audio Briefing State (article body locked to compact small size)
  const [isSpeaking, setIsSpeaking] = useState(false);

  // Adaptive Right Sidebar Exact-Height Balancing & Reading Progress
  const articleRef = useRef(null);
  const leftStackRef = useRef(null);
  const sidebarStackRef = useRef(null);
  const lastArticleHeightRef = useRef(0);
  const [fitState, setFitState] = useState({
    bottomLocation: 'sidebar',
    suggestionLimit: 3,
    outline: false,
    trending: 0,
    quote: false,
    tldr: false,
    done: false,
  });
  const [readProgress, setReadProgress] = useState(0);
  const [activeSectionIdx, setActiveSectionIdx] = useState(0);

  useEffect(() => {
    return () => {
      if ('speechSynthesis' in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, [storyId]);

  useEffect(() => {
    let isMounted = true;

    const currentCached =
      location.state?.story && String(location.state.story.id) === String(storyId)
        ? location.state.story
        : getCachedStoryById(storyId);

    const cachedVideos =
      getCachedStoryVideos(storyId) ||
      (currentCached?.videoRail?.length && !String(currentCached.videoRail[0]?.videoId || '').startsWith('yt_search_')
        ? currentCached.videoRail
        : null);

    if (cachedVideos && cachedVideos.length > 0) {
      setSidebarVideos(cachedVideos);
      setIsLoadingVideos(false);
    } else {
      setSidebarVideos([]);
      setIsLoadingVideos(true);
    }

    if (currentCached) {
      setStory(currentCached);
      setLoading(false);
      trackArticleRead(currentCached);
      setLikesCount(currentCached.likesCount || 0);
    } else {
      setLoading(true);
    }

    const cachedList = getCachedStories({ limit: 60 });
    if (cachedList && cachedList.length > 0) {
      setAllStories(cachedList);
    }

    // Fire Step 9 video discovery IMMEDIATELY in parallel (zero waterfall lag)
    if (!cachedVideos || cachedVideos.length === 0) {
      fetchStoryVideos(storyId)
        .then((freshRail) => {
          if (!isMounted) return;
          if (Array.isArray(freshRail) && freshRail.length > 0) {
            setSidebarVideos(freshRail);
          }
          setIsLoadingVideos(false);
        })
        .catch(() => {
          if (isMounted) setIsLoadingVideos(false);
        });
    }

    async function loadStory() {
      setError(null);
      setHydrationError(null);
      if (currentCached && !currentCached.hasFullContent) {
        setIsHydratingFull(true);
      }

      let lastErr = null;
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          const data = await fetchStoryById(storyId);
          if (isMounted) {
            setStory(data);
            if (data?.videoRail?.length > 0 && !String(data.videoRail[0]?.videoId || '').startsWith('yt_search_')) {
              setSidebarVideos((prev) => (prev.length > 0 ? prev : data.videoRail));
              setIsLoadingVideos(false);
            }
            trackArticleRead(data);
            setLikesCount(data.likesCount || 0);
            setLoading(false);
            setIsHydratingFull(false);
          }
          lastErr = null;
          break;
        } catch (err) {
          lastErr = err;
          if (attempt === 0) {
            await new Promise((r) => setTimeout(r, 700));
          }
        }
      }

      if (lastErr && isMounted) {
        setIsHydratingFull(false);
        if (!currentCached) {
          setError(lastErr.message || 'Story could not be loaded.');
          setLoading(false);
        } else if (!currentCached.hasFullContent) {
          setHydrationError('Showing executive brief while full report reconnects.');
        }
      }

      if (!cachedList || cachedList.length === 0) {
        fetchStories({ limit: 60 })
          .then((list) => {
            if (isMounted && list && list.length > 0) setAllStories(list);
          })
          .catch(() => {});
      }

      fetchStoryLikes(storyId)
        .then((likesRes) => {
          if (isMounted && likesRes) {
            setLikesCount(likesRes.likes_count ?? 0);
            setHasLiked(Boolean(likesRes.has_liked));
          }
        })
        .catch(() => {});
    }

    if (storyId) {
      loadStory();
    }

    window.scrollTo({ top: 0, behavior: 'instant' });

    return () => {
      isMounted = false;
    };
  }, [storyId]);

  // Reset adaptive fitter whenever story content, story list, or viewport width changes
  useEffect(() => {
    if (loading || !story) return undefined;

    const triggerRefit = () => {
      lastArticleHeightRef.current = articleRef.current?.offsetHeight || 0;
      setFitState({
        bottomLocation: 'sidebar',
        suggestionLimit: 3,
        outline: false,
        trending: 0,
        quote: false,
        tldr: false,
        done: false,
      });
    };

    triggerRefit();

    let observer;
    if (typeof ResizeObserver !== 'undefined' && articleRef.current) {
      observer = new ResizeObserver(() => {
        const currentH = articleRef.current?.offsetHeight || 0;
        if (Math.abs(currentH - lastArticleHeightRef.current) > 24) {
          triggerRefit();
        }
      });
      observer.observe(articleRef.current);
    }

    window.addEventListener('resize', triggerRefit);
    return () => {
      if (observer) observer.disconnect();
      window.removeEventListener('resize', triggerRefit);
    };
  }, [storyId, loading, story?.content, allStories.length]);

  useEffect(() => {
    if (loading || !story) return undefined;

    const handleScroll = () => {
      const articleEl = articleRef.current;
      if (!articleEl) return;
      const rect = articleEl.getBoundingClientRect();
      const totalScrollable = Math.max(1, rect.height - window.innerHeight * 0.55);
      const passed = Math.max(0, 96 - rect.top);
      const pct = Math.min(100, Math.max(0, Math.round((passed / totalScrollable) * 100)));
      setReadProgress(pct);

      const headings = articleEl.querySelectorAll('[data-story-section-idx]');
      let currentActive = 0;
      headings.forEach((node) => {
        const idx = Number(node.getAttribute('data-story-section-idx'));
        if (node.getBoundingClientRect().top <= 150) {
          currentActive = idx;
        }
      });
      setActiveSectionIdx(currentActive);
    };

    handleScroll();
    window.addEventListener('scroll', handleScroll, { passive: true });
    return () => window.removeEventListener('scroll', handleScroll);
  }, [storyId, loading, story?.content]);

  const handleToggleLike = async () => {
    if (isLiking || !story) return;
    setIsLiking(true);
    try {
      const res = await toggleStoryLike(story.id);
      if (res) {
        setLikesCount(res.likes_count ?? (hasLiked ? likesCount - 1 : likesCount + 1));
        setHasLiked(res.liked);
      }
    } catch {
      setHasLiked(!hasLiked);
      setLikesCount(hasLiked ? Math.max(0, likesCount - 1) : likesCount + 1);
    } finally {
      setIsLiking(false);
    }
  };

  const handleShare = () => {
    const url = window.location.href;
    if (navigator.share) {
      navigator.share({ title: story.headline, text: story.brief, url }).catch(() => copyToClipboard(url));
    } else {
      copyToClipboard(url);
    }
  };

  const copyToClipboard = (text) => {
    navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const trendingPool = (!loading && story)
    ? allStories
        .filter(
          (s) =>
            s.id !== story.id &&
            s.subcategory !== story.subcategory &&
            !(s.category === story.category && s.subcategory !== story.subcategory)
        )
        .slice(0, 10)
    : [];

  const preParsedSections = (!loading && story)
    ? (() => {
        const parsed = parseStructuredArticleContent(
          story.content,
          story.headline,
          story.category,
          story.subcategory,
          story.publishedAt,
          story.sourceName,
          sidebarVideos.length > 0 ? sidebarVideos : story.videoRail,
          story.entities,
          story.executiveSummary || story.brief
        );
        return {
          sectionsCount:
            parsed.rawSections && parsed.rawSections.length > 0
              ? parsed.rawSections.length
              : (parsed.sections || []).length,
          hasQuote: Boolean(parsed.pullQuote?.quote && parsed.pullQuote.quote.length >= 25),
          hasTldr: Array.isArray(parsed.tldr) && parsed.tldr.length > 0,
        };
      })()
    : { sectionsCount: 0, hasQuote: false, hasTldr: false };

  // Synchronously balance left & right column heights before paint (short AND long articles)
  useLayoutEffect(() => {
    if (loading || !story || fitState.done) return;

    if (window.innerWidth <= 1120) {
      setFitState({
        bottomLocation: 'sidebar',
        suggestionLimit: 3,
        outline: false,
        trending: 0,
        quote: false,
        tldr: false,
        done: true,
      });
      return;
    }

    const leftEl = leftStackRef.current || articleRef.current;
    const stackEl = sidebarStackRef.current;
    if (!leftEl || !stackEl) return;

    const leftH = leftEl.offsetHeight;
    const stackH = stackEl.offsetHeight;
    const gap = leftH - stackH;

    // 1. Short-article balancing: if right sidebar is taller than left column before adding fillers
    if (gap < -90 && !fitState.outline && fitState.trending === 0 && !fitState.quote && !fitState.tldr) {
      if (fitState.bottomLocation === 'sidebar') {
        setFitState((prev) => ({ ...prev, bottomLocation: 'left' }));
        return;
      }
      if (fitState.suggestionLimit > 1) {
        setFitState((prev) => ({ ...prev, suggestionLimit: prev.suggestionLimit - 1 }));
        return;
      }
      setFitState((prev) => ({ ...prev, done: true }));
      return;
    }

    // 2. Back off 1 upward step if an adaptive filler card pushed the right side taller
    if (gap < -16) {
      if (fitState.tldr) {
        setFitState((prev) => ({ ...prev, tldr: false, done: true }));
      } else if (fitState.quote) {
        setFitState((prev) => ({ ...prev, quote: false, done: true }));
      } else if (fitState.trending > 0) {
        setFitState((prev) => ({
          ...prev,
          trending: prev.trending <= 2 ? 0 : prev.trending - 1,
          done: true,
        }));
      } else if (fitState.outline) {
        setFitState((prev) => ({ ...prev, outline: false, done: true }));
      } else {
        setFitState((prev) => ({ ...prev, done: true }));
      }
      return;
    }

    // 3. Within 90px of bottom alignment — stop cleanly
    if (gap < 90) {
      setFitState((prev) => ({ ...prev, done: true }));
      return;
    }

    // 4. Fill remaining space on longer articles
    if (fitState.bottomLocation === 'sidebar' && !fitState.outline && preParsedSections.sectionsCount >= 2 && gap >= 165) {
      setFitState((prev) => ({ ...prev, outline: true }));
      return;
    }

    if (fitState.trending < trendingPool.length) {
      if (fitState.trending === 0 && gap >= 185 && trendingPool.length >= 2) {
        setFitState((prev) => ({ ...prev, trending: 2 }));
        return;
      }
      if (fitState.trending > 0 && gap >= 72) {
        setFitState((prev) => ({ ...prev, trending: prev.trending + 1 }));
        return;
      }
    }

    if (fitState.bottomLocation === 'sidebar' && !fitState.quote && preParsedSections.hasQuote && gap >= 135) {
      setFitState((prev) => ({ ...prev, quote: true }));
      return;
    }

    // 5. Extra-lengthy articles only: add At a Glance (3-point TL;DR) when gap still remains
    if (fitState.bottomLocation === 'sidebar' && !fitState.tldr && preParsedSections.hasTldr && gap >= 165) {
      setFitState((prev) => ({ ...prev, tldr: true }));
      return;
    }

    setFitState((prev) => ({ ...prev, done: true }));
  }, [
    loading,
    story,
    fitState,
    trendingPool.length,
    preParsedSections.sectionsCount,
    preParsedSections.hasQuote,
    preParsedSections.hasTldr,
  ]);

  if (loading) {
    return (
      <div className="story-object-view story-loading-skeleton" style={{ maxWidth: 1360, margin: '0 auto', paddingTop: 24 }}>
        <div className="skeleton-bar" style={{ height: 28, width: 220, marginBottom: 20 }} />
        <div className="skeleton-bar" style={{ height: 56, width: '85%', marginBottom: 16 }} />
        <div className="skeleton-bar" style={{ height: 24, width: '45%', marginBottom: 28 }} />
        <div className="skeleton-media-box" style={{ height: 420, width: '100%', borderRadius: 20, marginBottom: 32 }} />
      </div>
    );
  }

  if (error || !story) {
    return (
      <div className="story-object-view" style={{ maxWidth: 1360, margin: '0 auto', paddingTop: 30 }}>
        <button className="story-back-nav" onClick={() => navigate(-1)}>
          <ArrowLeft size={16} />
          <span>Go Back</span>
        </button>
        <ErrorState
          title="Story Not Found in Knowledge Base"
          error={error || `Story #${storyId} does not exist in the PostgreSQL knowledge base.`}
          onRetry={() => window.location.reload()}
        />
      </div>
    );
  }

  const catMeta = story.categoryMeta || getCategoryMeta(story.category);
  const accentColor = catMeta.color || '#00E5FF';
  const isSaved = savedStories.some((s) => s.id === story.id);
  const isWatchLater = watchLaterStories.some((s) => String(s.id) === String(story.id));

  const structured = parseStructuredArticleContent(
    story.content,
    story.headline,
    story.category,
    story.subcategory,
    story.publishedAt,
    story.sourceName,
    sidebarVideos.length > 0 ? sidebarVideos : story.videoRail,
    story.entities,
    story.executiveSummary || story.brief
  );

  const toggleSpeech = () => {
    if (!('speechSynthesis' in window)) {
      alert('Text-to-speech audio briefing is not supported in this browser.');
      return;
    }
    if (isSpeaking) {
      window.speechSynthesis.cancel();
      setIsSpeaking(false);
      return;
    }
    const textToRead = [
      story?.headline,
      structured?.leadParagraph,
      structured?.tldr?.map((t) => `${t.title}: ${t.text}`).join('. '),
    ]
      .filter(Boolean)
      .join('. ');

    const utterance = new SpeechSynthesisUtterance(textToRead);
    utterance.rate = 1.0;
    utterance.pitch = 1.0;
    utterance.onend = () => setIsSpeaking(false);
    utterance.onerror = () => setIsSpeaking(false);
    window.speechSynthesis.speak(utterance);
    setIsSpeaking(true);
  };

  // Adjacent story navigation
  const currentIndex = allStories.findIndex((s) => s.id === Number(storyId));
  const prevStory = currentIndex > 0 ? allStories[currentIndex - 1] : null;
  const nextStory =
    currentIndex >= 0 && currentIndex < allStories.length - 1
      ? allStories[currentIndex + 1]
      : null;

  // Subcategory and Related Stories for Sidebar (adaptively sized to article length)
  const subcategoryStories = allStories
    .filter((s) => s.id !== story.id && s.subcategory === story.subcategory)
    .slice(0, fitState.suggestionLimit);

  const relatedCategoryStories = allStories
    .filter((s) => s.id !== story.id && s.category === story.category && s.subcategory !== story.subcategory)
    .slice(0, fitState.suggestionLimit);

  const bylineDate = story.publishedAt
    ? new Date(story.publishedAt).toLocaleDateString(undefined, {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
      })
    : 'Recent';

  const originalPubDate = story.publishedAt
    ? new Date(story.publishedAt).toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      })
    : 'Recent';

  const ingestionDate = story.ingestedAt
    ? new Date(story.ingestedAt).toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      })
    : null;

  const videoPerspectives = (
    sidebarVideos && sidebarVideos.length > 0 ? sidebarVideos : story.videoRail || []
  ).slice(0, 5);

  const reportParagraphs =
    structured.paragraphs && structured.paragraphs.length > 0
      ? structured.paragraphs
      : [story.brief];

  const renderInlineText = (text = '') => {
    const str = String(text || '');
    const parts = str.split(/(\*\*[^*]+\*\*)/g);
    return parts.map((part, idx) => {
      if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
        return (
          <strong key={idx} className="narrative-inline-strong">
            {part.slice(2, -2)}
          </strong>
        );
      }
      return <React.Fragment key={idx}>{part}</React.Fragment>;
    });
  };

  const renderListItemBody = (rawText = '') => {
    const str = String(rawText || '').trim();
    if (!str.includes('**')) {
      const colonIdx = str.indexOf(':');
      if (colonIdx > 1 && colonIdx <= 48 && !/^https?$/i.test(str.slice(0, colonIdx))) {
        const label = str.slice(0, colonIdx + 1);
        const rest = str.slice(colonIdx + 1);
        return (
          <>
            <strong className="narrative-inline-strong">{label}</strong>
            {rest}
          </>
        );
      }
    }
    return renderInlineText(str);
  };

  const renderBlocks = (blocks = []) =>
    blocks.map((block, bIdx) =>
      block.type === 'list' ? (
        block.ordered ? (
          <ol key={bIdx} className="narrative-list narrative-list-ordered">
            {block.items.map((item, iIdx) => (
              <li key={iIdx} className="narrative-list-item">
                <span
                  className="narrative-list-marker"
                  style={{
                    color: accentColor,
                    borderColor: `${accentColor}44`,
                    background: `${accentColor}14`,
                  }}
                >
                  {item.num || iIdx + 1}
                </span>
                <span className="narrative-list-item-text">
                  {renderListItemBody(item.text)}
                </span>
              </li>
            ))}
          </ol>
        ) : (
          <ul key={bIdx} className="narrative-list narrative-list-bulleted">
            {block.items.map((item, iIdx) => (
              <li key={iIdx} className="narrative-list-item">
                <span className="narrative-list-dot" style={{ background: accentColor }} />
                <span className="narrative-list-item-text">
                  {renderListItemBody(item.text)}
                </span>
              </li>
            ))}
          </ul>
        )
      ) : (
        <p key={bIdx} className="narrative-paragraph">
          {renderInlineText(block.text)}
        </p>
      )
    );

  const articleSections =
    structured.rawSections && structured.rawSections.length > 0
      ? structured.rawSections
      : structured.sections || [];
  const introBlocks = structured.introBlocks || [];

  const showOutlineCard = fitState.outline && articleSections.length >= 2;
  const trendingStories = fitState.trending > 0 ? trendingPool.slice(0, fitState.trending) : [];
  const showSpotlightQuote =
    fitState.quote && Boolean(structured.pullQuote?.quote && structured.pullQuote.quote.length >= 25);
  const showTldrCard = fitState.tldr && Array.isArray(structured.tldr) && structured.tldr.length > 0;

  const stickyAnchorId = showTldrCard
    ? 'tldr'
    : showSpotlightQuote
      ? 'quote'
      : trendingStories.length > 0
        ? 'trending'
        : showOutlineCard
          ? 'outline'
          : fitState.bottomLocation === 'sidebar'
            ? 'bottom-line'
            : 'none';

  const entitiesCardNode = structured.entities && structured.entities.length > 0 && (
    <div
      className="sidebar-section-card suggestions-highlight-card sidebar-entities-card"
      style={{ '--card-accent': accentColor }}
    >
      <h4 className="sidebar-section-title">
        <Hash size={14} style={{ color: accentColor }} />
        <span>Related Topics &amp; Entities</span>
      </h4>
      <div className="entities-tag-list">
        {structured.entities.map((tag, tIdx) => (
          <button
            key={tIdx}
            type="button"
            className="entity-tag-pill"
            onClick={() => navigate(`/search?q=${encodeURIComponent(tag)}`)}
            style={{ '--accent': accentColor }}
          >
            #{tag}
          </button>
        ))}
      </div>
    </div>
  );

  const bottomLineCardNode = structured.takeaways && structured.takeaways.length > 0 && (
    <div className={fitState.bottomLocation === 'sidebar' && stickyAnchorId === 'bottom-line' ? 'story-sidebar-bottom-sticky' : ''}>
      <div className="sidebar-section-card sidebar-bottom-line-card">
        <div className="bottom-line-actionable-header">
          <div className="bottom-line-icon-badge">
            <CheckCircle2 size={16} style={{ color: '#10b981' }} />
          </div>
          <div>
            <h4 className="bottom-line-card-title">The Bottom Line</h4>
            <span className="bottom-line-card-sub">Verified Takeaways &amp; Strategic Summary</span>
          </div>
        </div>
        <div className="bottom-line-actionable-list">
          {structured.takeaways.map((takeaway, tIdx) => (
            <div key={tIdx} className="bottom-line-actionable-item">
              <span className="actionable-bullet" style={{ background: accentColor }} />
              <span className="actionable-text">{takeaway}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );

  return (
    <div className="story-object-view" style={{ maxWidth: 1480, margin: '0 auto', paddingBottom: 12 }}>
      {/* BAND 1: FULL-WIDTH HEADER (Category -> Full-Width Title -> Subtitle -> Byline) */}
      <div className="story-full-header-band">
        <div className="story-breadcrumb-strip story-top-breadcrumb-strip">
          <span
            className="category-badge"
            style={{
              borderColor: `${accentColor}55`,
              background: `${accentColor}18`,
              color: accentColor,
            }}
            onClick={() => navigate(`/category/${catMeta.slug || slugify(story.category)}`)}
          >
            <span className="category-badge-dot" style={{ background: accentColor }} />
            {story.category}
          </span>

          {story.subcategory && (
            <span
              className="story-subcategory-label"
              onClick={() =>
                navigate(
                  `/category/${catMeta.slug || slugify(story.category)}/${slugify(story.subcategory)}`
                )
              }
            >
              {story.subcategory}
            </span>
          )}

          {(prevStory || nextStory) && (
            <div className="story-nav-right-cluster" style={{ marginLeft: 'auto' }}>
              <div className="story-adjacent-nav">
                {prevStory && (
                  <button
                    className="action-icon-btn adjacent-btn"
                    onClick={() => navigate(`/story/${prevStory.id}`, { state: { story: prevStory } })}
                    title={`Previous: ${prevStory.headline}`}
                  >
                    <ChevronLeft size={14} />
                    <span className="adjacent-label">Prev</span>
                  </button>
                )}
                {nextStory && (
                  <button
                    className="action-icon-btn adjacent-btn"
                    onClick={() => navigate(`/story/${nextStory.id}`, { state: { story: nextStory } })}
                    title={`Next: ${nextStory.headline}`}
                  >
                    <span className="adjacent-label">Next</span>
                    <ChevronRight size={14} />
                  </button>
                )}
              </div>
            </div>
          )}
        </div>

        {/* 1. FULL-WIDTH TITLE */}
        <h1 className="story-object-headline">
          {story.originalTitle || story.headline}
        </h1>

        {/* 2. SUBTITLE */}
        {story.entities?.subtitle && (
          <p className="story-object-subtitle">{story.entities.subtitle}</p>
        )}

        {/* Clean Byline Row */}
        <div className="story-clean-byline-row">
          <div className="story-byline-source-group">
            <span
              className="story-byline-avatar"
              style={{ background: `linear-gradient(135deg, ${accentColor}, #6366f1)` }}
            >
              {(story.sourceName || 'E').charAt(0).toUpperCase()}
            </span>
            <span className="story-byline-source-name">{story.sourceName}</span>
            <CheckCircle2 size={14} className="story-byline-verified-icon" />
          </div>

          <span className="story-byline-sep">|</span>

          <div className="story-byline-meta-item">
            <Calendar size={14} />
            <span>{bylineDate}</span>
          </div>

          <span className="story-byline-sep">|</span>

          <div className="story-byline-meta-item">
            <BookOpen size={14} />
            <span>{(structured.readTime || '3 min read').replace(/^⚡\s*/, '')}</span>
          </div>

          <div className="story-byline-tools">
            <button
              type="button"
              className={`audio-briefing-toggle-btn compact-byline-listen ${isSpeaking ? 'speaking' : ''}`}
              onClick={toggleSpeech}
              title={isSpeaking ? 'Stop Audio Briefing' : 'Listen to Audio Briefing'}
              style={{
                borderColor: isSpeaking ? accentColor : 'rgba(255, 255, 255, 0.1)',
                background: isSpeaking ? `${accentColor}25` : 'rgba(255,255,255,0.04)',
                color: isSpeaking ? accentColor : '#e2e8f0',
              }}
            >
              {isSpeaking ? (
                <>
                  <VolumeX size={13} />
                  <span>Stop</span>
                </>
              ) : (
                <>
                  <Volume2 size={13} />
                  <span>Listen</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>

      {/* BAND 2: 3/4 HERO IMAGE + 1/4 5 VIDEO PERSPECTIVES (Matched Height, zero layout shift) */}
      <div className={`story-media-videos-grid ${videoPerspectives.length === 0 && !isLoadingVideos ? 'no-videos' : ''}`}>
        <div className="story-article-hero-media">
          <div className="story-object-media-frame">
            <ImageWithFallback
              src={story.imageUrl}
              alt={story.headline}
              category={story.category}
              subcategory={story.subcategory}
              aspectRatio="auto"
              size="hero"
              priority={true}
            />

            {/* Subtle Edge-Protection Vignette for Overlay Legibility */}
            <div className="hero-image-scrim" aria-hidden="true" />

            {/* Floating 60-Second Flash Bite Capsule (Top-Left of Hero Image) */}
            <div
              className="hero-flash-bite-overlay"
              onClick={() => setIsFlashModalOpen(true)}
              role="button"
              tabIndex={0}
              style={{ '--ring-accent': accentColor }}
              title="Tap for 60-second Smart Brevity brief"
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  setIsFlashModalOpen(true);
                }
              }}
            >
              <div className="flash-capsule-content">
                <div className="flash-ring-wrapper">
                  <div className="flash-ring-glow" />
                  <div className="flash-ring-inner">
                    <ImageWithFallback
                      src={story.imageUrl}
                      alt={story.headline}
                      category={story.category}
                      subcategory={story.subcategory}
                      className="flash-ring-avatar"
                      size="thumb"
                    />
                  </div>
                  <span className="flash-ring-pulse-badge">
                    <Zap size={7.5} />
                  </span>
                </div>

                <div className="flash-capsule-meta">
                  <span className="flash-capsule-kicker" style={{ color: accentColor }}>
                    <span
                      className="flash-live-dot"
                      style={{ background: accentColor, boxShadow: `0 0 8px ${accentColor}` }}
                    />
                    <span>60s FLASH BITE</span>
                  </span>
                  <span className="flash-capsule-sub">3-Bullet Quick Summary</span>
                </div>

                <span
                  className="flash-overlay-cta-chip"
                  style={{
                    color: '#FFFFFF',
                    borderColor: `${accentColor}88`,
                    background: `linear-gradient(135deg, ${accentColor}38, ${accentColor}1f)`,
                    boxShadow: `0 0 14px ${accentColor}26`,
                  }}
                >
                  <span>Read in 60s</span>
                  <ArrowRight size={10.5} className="flash-overlay-cta-arrow" />
                </span>
              </div>
            </div>

            {/* Floating High-Contrast Action Dock (Bottom-Right of Hero Image) */}
            <div className="hero-image-actions-dock" role="toolbar" aria-label="Story Actions">
              <button
                type="button"
                className={`hero-dock-btn dock-btn-save ${isSaved ? 'active-amber' : ''}`}
                onClick={() => onToggleSave && onToggleSave(story)}
                title={isSaved ? 'Story is saved' : 'Save Story'}
              >
                <Bookmark
                  size={13.5}
                  className="dock-btn-icon"
                  fill={isSaved ? '#FFB020' : 'none'}
                />
                <span>{isSaved ? 'Saved' : 'Save Story'}</span>
              </button>

              <span className="hero-dock-divider" aria-hidden="true" />

              <button
                type="button"
                className={`hero-dock-btn dock-btn-queue ${isWatchLater ? 'active-amber' : ''}`}
                onClick={() => onToggleWatchLater && onToggleWatchLater(story)}
                title={isWatchLater ? 'In Watch Later' : 'Watch Later'}
              >
                <Clock
                  size={13.5}
                  className="watch-later-clock dock-btn-icon"
                  fill="none"
                  strokeWidth={isWatchLater ? 2.3 : 2}
                />
                <span>{isWatchLater ? 'In Queue' : 'Watch Later'}</span>
              </button>

              <span className="hero-dock-divider" aria-hidden="true" />

              <button
                type="button"
                className={`hero-dock-btn dock-btn-share ${copied ? 'active-emerald' : ''}`}
                onClick={handleShare}
                title="Share Story"
              >
                {copied ? (
                  <Check size={13.5} className="dock-btn-icon" />
                ) : (
                  <Share2 size={13.5} className="dock-btn-icon" />
                )}
                <span>{copied ? 'Copied!' : 'Share Story'}</span>
              </button>

              {story.googleDoc?.document_url && (
                <>
                  <span className="hero-dock-divider" aria-hidden="true" />
                  <a
                    href={story.googleDoc.document_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="hero-dock-btn hero-dock-doc-btn"
                    title="Open Google Doc in Google Drive"
                  >
                    <FileText size={13.5} className="dock-btn-icon" />
                    <span>Doc</span>
                    <ExternalLink size={10} />
                  </a>
                </>
              )}
            </div>
          </div>
        </div>

        {(videoPerspectives.length > 0 || isLoadingVideos) && (
          <div className="sidebar-video-perspectives-card">
            <div className="sidebar-video-header">
              <div className="sidebar-video-header-icon">
                <Play size={11} fill="#070912" color="#070912" />
              </div>
              <div className="sidebar-video-header-text">
                <h3 className="sidebar-video-title">
                  {videoPerspectives.length > 0
                    ? `${videoPerspectives.length} Video Perspectives`
                    : 'Loading 5 Video Perspectives'}
                </h3>
              </div>
            </div>

            <div className="sidebar-video-list">
              {videoPerspectives.length === 0 && isLoadingVideos
                ? [0, 1, 2, 3, 4].map((slot) => (
                    <div key={slot} className="sidebar-video-item sidebar-video-skeleton-item" aria-hidden="true">
                      <div className="sidebar-video-thumb sidebar-video-skeleton-box" />
                      <div className="sidebar-video-info">
                        <div className="sidebar-video-skeleton-line" style={{ width: '92%' }} />
                        <div className="sidebar-video-skeleton-line" style={{ width: '58%' }} />
                        <div className="sidebar-video-skeleton-pill" />
                      </div>
                    </div>
                  ))
                : videoPerspectives.map((vid, idx) => {
                const rawType = (vid.type || vid.role || 'official').toLowerCase();
                const roleStyle = PERSPECTIVE_ROLE_STYLES[rawType] || {
                  label: vid.type || vid.role || 'Perspective',
                  color: accentColor,
                  bg: `${accentColor}1a`,
                  border: `${accentColor}4d`,
                  thumbBorder: `${accentColor}77`,
                };

                return (
                  <div
                    key={vid.id || idx}
                    className="sidebar-video-item"
                    style={{ '--role-color': roleStyle.color }}
                    title={vid.title}
                    onClick={() => {
                      setModalVideoIndex(idx);
                      setIsModalOpen(true);
                    }}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setModalVideoIndex(idx);
                        setIsModalOpen(true);
                      }
                    }}
                  >
                    <div
                      className="sidebar-video-thumb"
                      style={{ borderColor: roleStyle.thumbBorder }}
                    >
                      <img
                        src={vid.thumbnail || story.imageUrl || story.fallbackImageUrl}
                        alt={vid.title}
                        loading="lazy"
                        onError={(e) => {
                          const fallback = story.imageUrl || story.fallbackImageUrl;
                          if (fallback && e.currentTarget.src !== fallback) {
                            e.currentTarget.src = fallback;
                          }
                        }}
                      />
                      <span className="sidebar-video-duration">
                        {vid.duration || '2:30'}
                      </span>
                    </div>

                    <div className="sidebar-video-info">
                      <h4 className="sidebar-video-item-title">{vid.title}</h4>
                      <span
                        className="sidebar-video-role-pill"
                        style={{
                          color: roleStyle.color,
                          background: roleStyle.bg,
                          borderColor: roleStyle.border,
                        }}
                      >
                        {roleStyle.label}
                      </span>
                    </div>

                    <span className="sidebar-video-play-circle" aria-hidden="true">
                      <Play size={9.5} fill="currentColor" />
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* BAND 3: 3/4 DIRECT ARTICLE BODY + 1/4 SIDEBAR (Provenance -> Related) */}
      <div className="story-article-two-column">
        <div className="story-article-main-col">
          <div className="story-left-inner-stack" ref={leftStackRef}>
            {/* ARTICLE STARTS DIRECTLY */}
            <article ref={articleRef} className="story-article-narrative-flow story-direct-article-flow text-size-sm">
            {isHydratingFull && (
              <div style={{ fontSize: 13, color: '#94a3b8', marginBottom: 4 }}>
                Loading complete article details...
              </div>
            )}
            {hydrationError && (
              <div style={{ fontSize: 13, color: '#fbbf24', marginBottom: 4 }}>
                {hydrationError}{' '}
                <button
                  type="button"
                  onClick={() => window.location.reload()}
                  style={{
                    color: accentColor,
                    textDecoration: 'underline',
                    background: 'none',
                    border: 'none',
                    cursor: 'pointer',
                  }}
                >
                  Retry
                </button>
              </div>
            )}

            {articleSections.length > 0 ? (
              <>
                {introBlocks.length > 0 && (
                  <div className="article-narrative-section">{renderBlocks(introBlocks)}</div>
                )}
                {articleSections.map((sec, sIdx) => (
                  <div
                    key={sIdx}
                    id={`story-section-${sIdx}`}
                    data-story-section-idx={sIdx}
                    className="article-narrative-section"
                  >
                    <h3 className="article-section-heading">
                      <span className="heading-accent-bar" style={{ background: accentColor }} />
                      <span>{sec.heading}</span>
                    </h3>
                    {sec.blocks && sec.blocks.length > 0
                      ? renderBlocks(sec.blocks)
                      : sec.paragraphs.map((p, pIdx) => (
                          <p key={pIdx} className="narrative-paragraph">
                            {renderInlineText(p)}
                          </p>
                        ))}
                  </div>
                ))}
              </>
            ) : (
              reportParagraphs.map((paragraph, pIdx) => (
                <p key={pIdx} className="narrative-paragraph">
                  {renderInlineText(paragraph)}
                </p>
              ))
            )}

            </article>

            {fitState.bottomLocation === 'left' && (entitiesCardNode || bottomLineCardNode) && (
              <div className="story-left-balanced-tail">
                {entitiesCardNode}
                {bottomLineCardNode}
              </div>
            )}
          </div>
        </div>

        {/* RIGHT SIDEBAR: Core Stack -> Exact-Fit Adaptive Cards */}
        <aside className="story-article-sidebar">
          <div
            className={`story-sidebar-inner-stack ${fitState.done ? 'is-fitted' : ''}`}
            ref={sidebarStackRef}
          >
            {/* Source Provenance & Legal */}
            <div className="sidebar-section-card provenance-card">
            <h4 className="sidebar-section-title">
              <ShieldCheck size={13.5} style={{ color: '#10b981' }} />
              <span>Source Provenance & Legal</span>
            </h4>

            <div className="sources-list-grid">
              <div className="source-item-row">
                <span>Primary Publisher:</span>
                <strong style={{ color: '#ffffff' }}>{story.sourceName}</strong>
              </div>

              <div className="source-item-row">
                <span>Published On:</span>
                <strong style={{ color: '#ffffff' }}>{originalPubDate}</strong>
              </div>

              <div className="source-item-row">
                <span>ESTD Intelligence:</span>
                <span style={{ color: '#10b981', fontWeight: 600 }}>ESTD Verified Synthesis Engine</span>
              </div>

              <div className="source-item-row">
                <span>Ingested On:</span>
                <strong style={{ color: '#ffffff' }}>{ingestionDate || 'Real-Time Ingestion'}</strong>
              </div>

              {story.sourceUrl && (
                <div className="source-item-row">
                  <span>Original Source:</span>
                  <a
                    href={story.sourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    title="Read original source"
                  >
                    <span>Read Article</span>
                    <ExternalLink size={11} />
                  </a>
                </div>
              )}
            </div>

            <p className="provenance-disclaimer">
              Synthesized by ESTD under news intelligence principles. Original reporting remains copyright of {story.sourceName}.
            </p>
          </div>

          {/* 5. More & Related Stories */}
          {(subcategoryStories.length > 0 || relatedCategoryStories.length > 0) && (
            <div className="story-sidebar-sticky-tail">
              {subcategoryStories.length > 0 && (
                <div
                  className="sidebar-section-card suggestions-highlight-card"
                  style={{ '--card-accent': accentColor }}
                >
                  <h4 className="sidebar-section-title">
                    <Layers size={15} style={{ color: accentColor }} />
                    <span>More in {story.subcategory}</span>
                  </h4>

                  <div className="related-stories-container">
                    {subcategoryStories.map((item) => (
                      <div
                        key={item.id}
                        className="related-story-card"
                        onClick={() => navigate(`/story/${item.id}`, { state: { story: item } })}
                      >
                        <h5>{item.headline}</h5>
                        <div className="related-story-meta">
                          <span>{item.sourceName}</span>
                          <span className="related-video-pill">
                            <Video size={11} />
                            {item.videoRail?.length || 5} videos
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {relatedCategoryStories.length > 0 && (
                <div
                  className="sidebar-section-card suggestions-highlight-card"
                  style={{ '--card-accent': accentColor }}
                >
                  <h4 className="sidebar-section-title">
                    <Sparkles size={15} style={{ color: accentColor }} />
                    <span>Related {story.category} Stories</span>
                  </h4>

                  <div className="related-stories-container">
                    {relatedCategoryStories.map((item) => (
                      <div
                        key={item.id}
                        className="related-story-card"
                        onClick={() => navigate(`/story/${item.id}`, { state: { story: item } })}
                      >
                        <h5>{item.headline}</h5>
                        <div className="related-story-meta">
                          <span>{item.subcategory}</span>
                          <span>{item.sourceName}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* 6 & 7. Related Topics & Entities + The Bottom Line (placed here when article length supports it) */}
          {fitState.bottomLocation === 'sidebar' && entitiesCardNode}
          {fitState.bottomLocation === 'sidebar' && bottomLineCardNode}

          {/* 8. Adaptive Card: In This Article (Section Jump + Live Reading Progress) */}
          {showOutlineCard && (
            <div className={stickyAnchorId === 'outline' ? 'story-sidebar-bottom-sticky' : ''}>
              <div
                className="sidebar-section-card suggestions-highlight-card sidebar-outline-card"
                style={{ '--card-accent': accentColor }}
              >
                <div className="sidebar-outline-header">
                  <h4 className="sidebar-section-title" style={{ marginBottom: 0 }}>
                    <List size={14} style={{ color: accentColor }} />
                    <span>In This Article</span>
                  </h4>
                  <span className="sidebar-outline-progress-pill" style={{ color: accentColor }}>
                    {readProgress}% read
                  </span>
                </div>
                <div className="sidebar-outline-progress-track">
                  <div
                    className="sidebar-outline-progress-fill"
                    style={{ width: `${readProgress}%`, background: accentColor }}
                  />
                </div>
                <div className="sidebar-outline-list">
                  {articleSections.slice(0, 6).map((sec, sIdx) => (
                    <button
                      key={sIdx}
                      type="button"
                      className={`sidebar-outline-item ${activeSectionIdx === sIdx ? 'active' : ''}`}
                      onClick={() => {
                        const target = document.getElementById(`story-section-${sIdx}`);
                        if (target) {
                          target.scrollIntoView({ behavior: 'smooth', block: 'start' });
                        }
                      }}
                    >
                      <span className="sidebar-outline-num">{String(sIdx + 1).padStart(2, '0')}</span>
                      <span className="sidebar-outline-text">{sec.heading}</span>
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* 9. Adaptive Card: Trending Across ESTD (Exact-fit count) */}
          {trendingStories.length > 0 && (
            <div className={stickyAnchorId === 'trending' ? 'story-sidebar-bottom-sticky' : ''}>
              <div
                className="sidebar-section-card suggestions-highlight-card"
                style={{ '--card-accent': accentColor }}
              >
                <h4 className="sidebar-section-title">
                  <TrendingUp size={15} style={{ color: accentColor }} />
                  <span>Trending Across ESTD</span>
                </h4>

                <div className="related-stories-container">
                  {trendingStories.map((item) => (
                    <div
                      key={item.id}
                      className="related-story-card"
                      onClick={() => navigate(`/story/${item.id}`, { state: { story: item } })}
                    >
                      <h5>{item.headline}</h5>
                      <div className="related-story-meta">
                        <span>{item.category || item.subcategory}</span>
                        <span>{item.sourceName}</span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* 10. Adaptive Card: Spotlight Quote */}
          {showSpotlightQuote && (
            <div className={stickyAnchorId === 'quote' ? 'story-sidebar-bottom-sticky' : ''}>
              <div
                className="sidebar-section-card suggestions-highlight-card sidebar-quote-card"
                style={{ '--card-accent': accentColor }}
              >
                <h4 className="sidebar-section-title">
                  <Quote size={14} style={{ color: accentColor }} />
                  <span>Key Highlight</span>
                </h4>
                <blockquote className="sidebar-spotlight-quote">
                  &ldquo;{structured.pullQuote.quote}&rdquo;
                </blockquote>
                {structured.pullQuote.author && (
                  <div className="sidebar-spotlight-author">&mdash; {structured.pullQuote.author}</div>
                )}
              </div>
            </div>
          )}

          {/* 11. Adaptive Card (Extra-Lengthy Articles Only): At a Glance 3-Point Brief */}
          {showTldrCard && (
            <div className={stickyAnchorId === 'tldr' ? 'story-sidebar-bottom-sticky' : ''}>
              <div
                className="sidebar-section-card suggestions-highlight-card sidebar-tldr-card"
                style={{ '--card-accent': accentColor }}
              >
                <h4 className="sidebar-section-title">
                  <Zap size={14} style={{ color: accentColor }} />
                  <span>At a Glance</span>
                </h4>
                <div className="sidebar-tldr-list">
                  {structured.tldr.map((item, idx) => (
                    <div key={idx} className="sidebar-tldr-item">
                      <span className="sidebar-tldr-title" style={{ color: accentColor }}>
                        {item.title}
                      </span>
                      <p className="sidebar-tldr-text">{item.text}</p>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
          </div>
        </aside>
      </div>

      {/* FULL-WIDTH BOTTOM BAND: Engagement Dock */}
      <div className="story-article-bottom-band">
        <div
          className="story-engagement-dock"
          style={{ '--dock-accent': accentColor }}
        >
          <div className="engagement-prompt-group">
            <div
              className="engagement-icon-badge"
              style={{
                background: `${accentColor}1c`,
                borderColor: `${accentColor}55`,
                color: accentColor,
                boxShadow: `0 0 16px ${accentColor}26`,
              }}
            >
              <Sparkles size={17} />
            </div>
            <div className="engagement-prompt">
              <span className="prompt-label">Did you find this report informative?</span>
              <span className="prompt-sub">Calibrate the ESTD intelligence recommendation engine</span>
            </div>
          </div>

          <div className="engagement-actions-row">
            <button
              type="button"
              className={`dock-btn dock-btn-helpful ${hasLiked ? 'liked' : ''}`}
              onClick={handleToggleLike}
              disabled={isLiking}
              style={{
                borderColor: hasLiked ? accentColor : `${accentColor}55`,
                background: hasLiked ? `${accentColor}28` : `${accentColor}12`,
                color: hasLiked ? '#ffffff' : '#f1f5f9',
                boxShadow: hasLiked ? `0 0 18px ${accentColor}38` : undefined,
              }}
            >
              <Flame
                size={15.5}
                style={{ color: accentColor }}
                fill={hasLiked ? accentColor : 'none'}
              />
              <span>{hasLiked ? 'Verified & Helpful' : 'Helpful Story'} ({likesCount})</span>
            </button>

            <button
              type="button"
              className={`dock-btn dock-btn-share ${copied ? 'copied' : ''}`}
              onClick={handleShare}
            >
              {copied ? (
                <Check size={15.5} style={{ color: '#34d399' }} />
              ) : (
                <Share2 size={15.5} style={{ color: '#34d399' }} />
              )}
              <span>{copied ? 'Copied Link!' : 'Share Story'}</span>
            </button>

            <button
              type="button"
              className={`dock-btn dock-btn-save ${isSaved ? 'saved' : ''}`}
              onClick={() => onToggleSave && onToggleSave(story)}
            >
              <Bookmark
                size={15.5}
                style={{ color: isSaved ? '#FFB020' : '#38BDF8' }}
                fill={isSaved ? '#FFB020' : 'none'}
              />
              <span>{isSaved ? 'Saved in Library' : 'Save Story'}</span>
            </button>

            <button
              type="button"
              className="dock-btn back-to-top-btn"
              onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}
              title="Scroll back to top"
            >
              <ArrowUp size={15} />
              <span>Top</span>
            </button>
          </div>
        </div>
      </div>

      {/* Interactive In-Story Video Modal Player */}
      {isModalOpen && (
        <VideoModalPlayer
          isOpen={isModalOpen}
          onClose={() => setIsModalOpen(false)}
          story={{ ...story, videoRail: videoPerspectives }}
          initialVideoIndex={modalVideoIndex}
          accentColor={accentColor}
          isSaved={isSaved}
          onToggleSave={onToggleSave}
        />
      )}

      {/* Interactive 60-Second Flash Bite Modal Viewer (Locked strictly to current article) */}
      <FlashBiteModal
        isOpen={isFlashModalOpen}
        story={story}
        stories={[story]}
        onClose={() => setIsFlashModalOpen(false)}
      />
    </div>
  );
}
