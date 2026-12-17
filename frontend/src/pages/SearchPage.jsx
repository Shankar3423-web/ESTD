import React, { useState, useEffect } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Search,
  X,
  Sparkles,
  ShieldCheck,
  Zap,
  ArrowUp,
  TrendingUp,
  Globe,
  Cpu,
  Trophy,
  CheckCircle2,
  ChevronRight,
  Flame,
  Radio,
} from 'lucide-react';
import StoryCard from '../components/story/StoryCard';
import VideoRail from '../components/story/VideoRail';
import VideoModalPlayer from '../components/story/VideoModalPlayer';
import ErrorState from '../components/common/ErrorState';
import { askEstdIntelligence } from '../api/estdApi';

const SUGGESTED_PROMPTS = [
  {
    icon: Trophy,
    text: 'What happened in the latest Cricket match?',
  },
  {
    icon: Cpu,
    text: 'Explain OpenAI strategy and latest AI developments',
  },
  {
    icon: TrendingUp,
    text: 'Summarize today’s top financial markets & business news',
  },
  {
    icon: Globe,
    text: 'Key updates in global affairs, energy & climate',
  },
];

export default function SearchPage({
  savedStories = [],
  onToggleSave,
  onListen,
}) {
  const [searchParams, setSearchParams] = useSearchParams();
  const queryParam = searchParams.get('q') || '';
  const categoryParam = searchParams.get('category') || 'All';
  const isRadarSource = searchParams.get('from') === 'radar';

  // Cancel any lingering browser speech synthesis
  useEffect(() => {
    if ('speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
    return () => {
      if ('speechSynthesis' in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, []);

  const [inputVal, setInputVal] = useState(queryParam);
  const [selectedCategory, setSelectedCategory] = useState(categoryParam);
  const [synthesisData, setSynthesisData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  // Video Modal State
  const [modalStory, setModalStory] = useState(null);
  const [modalVideoIndex, setModalVideoIndex] = useState(0);
  const [isModalOpen, setIsModalOpen] = useState(false);

  // Sync input value with URL queryParam
  useEffect(() => {
    setInputVal(queryParam);
  }, [queryParam]);

  // Sync category state with URL param
  useEffect(() => {
    if (categoryParam) {
      setSelectedCategory(categoryParam);
    }
  }, [categoryParam]);

  // Execute AI Intelligence Search when queryParam changes
  useEffect(() => {
    if (!queryParam.trim()) {
      setSynthesisData(null);
      return;
    }

    let isMounted = true;
    async function executeIntelligenceQuery() {
      setLoading(true);
      setError(null);
      try {
        const response = await askEstdIntelligence({
          query: queryParam.trim(),
          category: selectedCategory !== 'All' ? selectedCategory : undefined,
          limit: 20,
        });
        if (isMounted) {
          setSynthesisData(response);
        }
      } catch (err) {
        if (isMounted) {
          console.error('Ask ESTD failed:', err);
          setError(err.message || 'Failed to synthesize intelligence.');
        }
      } finally {
        if (isMounted) {
          setLoading(false);
        }
      }
    }

    executeIntelligenceQuery();
    return () => {
      isMounted = false;
    };
  }, [queryParam, selectedCategory]);

  const handleSubmit = (e) => {
    e.preventDefault();
    if (inputVal.trim()) {
      const params = { q: inputVal.trim() };
      if (selectedCategory && selectedCategory !== 'All') {
        params.category = selectedCategory;
      }
      setSearchParams(params);
    }
  };

  const handleClear = () => {
    setInputVal('');
    const params = {};
    if (selectedCategory && selectedCategory !== 'All') {
      params.category = selectedCategory;
    }
    setSearchParams(params);
    setSynthesisData(null);
  };

  const handleTopicClick = (topicName) => {
    setInputVal(topicName);
    const params = { q: topicName };
    if (selectedCategory && selectedCategory !== 'All') {
      params.category = selectedCategory;
    }
    setSearchParams(params);
  };

  const topArticle = synthesisData?.articles?.[0] || null;
  const videoRail = topArticle?.video_rail || [];
  const isLanding = !queryParam.trim() && !loading && !error;

  return (
    <div style={{ maxWidth: 1240, margin: '0 auto', paddingBottom: 80, paddingLeft: 16, paddingRight: 16 }}>
      {/* Clean ChatGPT-style Centered Landing View (when no query is active) */}
      {isLanding ? (
        <div
          style={{
            minHeight: 'calc(100vh - 180px)',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            padding: '24px 0',
          }}
        >
          <div style={{ width: '100%', maxWidth: 680 }}>
            <h1
              style={{
                fontSize: 28,
                fontWeight: 600,
                color: '#ffffff',
                textAlign: 'center',
                letterSpacing: '-0.02em',
                margin: '0 0 28px 0',
              }}
            >
              What&apos;s on your mind today?
            </h1>

            {/* Rounded Pill Search Bar */}
            <form onSubmit={handleSubmit} style={{ position: 'relative', width: '100%' }}>
              <Search
                size={18}
                style={{
                  position: 'absolute',
                  left: 20,
                  top: '50%',
                  transform: 'translateY(-50%)',
                  color: '#94a3b8',
                  pointerEvents: 'none',
                }}
              />
              <input
                type="text"
                className="search-input"
                style={{
                  width: '100%',
                  boxSizing: 'border-box',
                  padding: '15px 96px 15px 48px',
                  fontSize: 15.5,
                  borderRadius: 9999,
                  background: '#161922',
                  color: '#ffffff',
                  border: '1px solid rgba(255, 255, 255, 0.12)',
                  boxShadow: '0 6px 24px rgba(0, 0, 0, 0.35)',
                  outline: 'none',
                  transition: 'border-color 0.2s ease, box-shadow 0.2s ease',
                }}
                placeholder="Ask ESTD"
                value={inputVal}
                onChange={(e) => setInputVal(e.target.value)}
              />

              <div
                style={{
                  position: 'absolute',
                  right: 8,
                  top: '50%',
                  transform: 'translateY(-50%)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                }}
              >
                {inputVal && (
                  <button
                    type="button"
                    onClick={handleClear}
                    style={{
                      color: '#94a3b8',
                      background: 'none',
                      border: 'none',
                      cursor: 'pointer',
                      padding: 6,
                      display: 'flex',
                      alignItems: 'center',
                    }}
                    title="Clear query"
                  >
                    <X size={16} />
                  </button>
                )}
                <button
                  type="submit"
                  aria-label="Ask ESTD"
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    width: 36,
                    height: 36,
                    borderRadius: '50%',
                    border: 'none',
                    background: inputVal.trim() ? '#ffffff' : 'rgba(255, 255, 255, 0.12)',
                    color: inputVal.trim() ? '#0b0d12' : '#94a3b8',
                    cursor: 'pointer',
                    transition: 'all 0.15s ease',
                  }}
                >
                  <ArrowUp size={18} />
                </button>
              </div>
            </form>

            {/* 4 Clean Suggestions List */}
            <div style={{ marginTop: 18, display: 'flex', flexDirection: 'column', gap: 2 }}>
              {SUGGESTED_PROMPTS.map((item) => {
                const IconComp = item.icon;
                return (
                  <button
                    key={item.text}
                    type="button"
                    onClick={() => handleTopicClick(item.text)}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 14,
                      width: '100%',
                      textAlign: 'left',
                      padding: '11px 16px',
                      borderRadius: 12,
                      background: 'transparent',
                      border: 'none',
                      color: '#cbd5e1',
                      fontSize: 14.5,
                      cursor: 'pointer',
                      transition: 'background 0.15s ease, color 0.15s ease',
                    }}
                    onMouseEnter={(e) => {
                      e.currentTarget.style.background = 'rgba(255, 255, 255, 0.05)';
                      e.currentTarget.style.color = '#ffffff';
                    }}
                    onMouseLeave={(e) => {
                      e.currentTarget.style.background = 'transparent';
                      e.currentTarget.style.color = '#cbd5e1';
                    }}
                  >
                    <IconComp size={16} style={{ color: '#94a3b8', flexShrink: 0 }} />
                    <span>{item.text}</span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      ) : (
        /* Compact Search Bar when viewing results / loading / error */
        <div
          style={{
            padding: '20px 0 18px',
            borderBottom: '1px solid rgba(255,255,255,0.08)',
            marginBottom: 24,
          }}
        >
          <form
            onSubmit={handleSubmit}
            style={{
              position: 'relative',
              maxWidth: 720,
              margin: '0 auto',
            }}
          >
            <Search
              size={18}
              style={{
                position: 'absolute',
                left: 18,
                top: '50%',
                transform: 'translateY(-50%)',
                color: '#94a3b8',
                pointerEvents: 'none',
              }}
            />
            <input
              type="text"
              className="search-input"
              style={{
                width: '100%',
                boxSizing: 'border-box',
                padding: '13px 92px 13px 46px',
                fontSize: 15,
                borderRadius: 9999,
                background: '#161922',
                color: '#ffffff',
                border: '1px solid rgba(255, 255, 255, 0.12)',
                outline: 'none',
              }}
              placeholder="Ask ESTD"
              value={inputVal}
              onChange={(e) => setInputVal(e.target.value)}
            />
            <div
              style={{
                position: 'absolute',
                right: 8,
                top: '50%',
                transform: 'translateY(-50%)',
                display: 'flex',
                alignItems: 'center',
                gap: 6,
              }}
            >
              {inputVal && (
                <button
                  type="button"
                  onClick={handleClear}
                  style={{
                    color: '#94a3b8',
                    background: 'none',
                    border: 'none',
                    cursor: 'pointer',
                    padding: 6,
                    display: 'flex',
                    alignItems: 'center',
                  }}
                  title="Clear query"
                >
                  <X size={16} />
                </button>
              )}
              <button
                type="submit"
                aria-label="Ask ESTD"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  width: 34,
                  height: 34,
                  borderRadius: '50%',
                  border: 'none',
                  background: inputVal.trim() ? '#ffffff' : 'rgba(255, 255, 255, 0.12)',
                  color: inputVal.trim() ? '#0b0d12' : '#94a3b8',
                  cursor: 'pointer',
                }}
              >
                <ArrowUp size={17} />
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Loading Skeleton & Pulse */}
      {loading && (
        <div
          style={{
            background: 'linear-gradient(135deg, #0e121e, #0a0d14)',
            border: '1px solid rgba(0, 229, 255, 0.25)',
            borderRadius: 18,
            padding: 32,
            marginTop: 20,
            marginBottom: 36,
            textAlign: 'center',
          }}
        >
          <div
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              width: 52,
              height: 52,
              borderRadius: '50%',
              background: 'rgba(0, 229, 255, 0.1)',
              border: '1px solid rgba(0, 229, 255, 0.3)',
              marginBottom: 16,
              animation: 'spin 2s linear infinite',
            }}
          >
            <Sparkles size={26} style={{ color: '#00E5FF' }} />
          </div>
          <h3 style={{ fontSize: 18, fontWeight: 700, color: '#ffffff', marginBottom: 8 }}>
            Synthesizing Intelligence on "{queryParam}"...
          </h3>
          <p style={{ fontSize: 13.5, color: '#94a3b8', maxWidth: 520, margin: '0 auto' }}>
            Actively analyzing wire dispatches, verifying source integrity, and drafting your executive briefing.
          </p>
        </div>
      )}

      {/* Error State */}
      {!loading && error && (
        <ErrorState
          title="Intelligence Synthesis Failed"
          error={error}
          onRetry={() => setSearchParams({ q: queryParam, category: selectedCategory })}
        />
      )}

      {/* SYNTHESIZED INTELLIGENCE ANSWER PANEL (When search query returned results) */}
      {!loading && !error && synthesisData && (
        <>
          <section
            style={{
              background: 'linear-gradient(135deg, #0E121E 0%, #0A0D15 100%)',
              border: '1px solid rgba(0, 229, 255, 0.35)',
              borderRadius: 18,
              padding: '24px 28px',
              marginBottom: 32,
              boxShadow: '0 12px 36px rgba(0, 229, 255, 0.08)',
              position: 'relative',
              overflow: 'hidden',
            }}
          >
            {/* Header Badges */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 14 }}>
              <span
                style={{
                  fontSize: 11,
                  fontWeight: 800,
                  textTransform: 'uppercase',
                  letterSpacing: '0.08em',
                  padding: '3px 10px',
                  borderRadius: 9999,
                  background: 'rgba(0, 229, 255, 0.15)',
                  color: '#00E5FF',
                  border: '1px solid rgba(0, 229, 255, 0.3)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 5,
                }}
              >
                <Sparkles size={12} />
                ESTD Intelligence Synthesis
              </span>

              {synthesisData.has_estd_articles ? (
                <span
                  style={{
                    fontSize: 11.5,
                    color: '#10B981',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 5,
                    fontWeight: 600,
                  }}
                >
                  <ShieldCheck size={14} />
                  Grounded in {synthesisData.articles_count} verified ESTD wire reports
                </span>
              ) : (
                <span
                  style={{
                    fontSize: 11.5,
                    color: '#FFB020',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 5,
                    fontWeight: 600,
                  }}
                >
                  <Zap size={13} />
                  Live AI Knowledge Synthesis • Related ESTD Wire Below
                </span>
              )}

              {synthesisData.cached && (
                <span style={{ fontSize: 11, color: '#64748b' }}>
                  • Instant cache hit
                </span>
              )}

              {isRadarSource && (
                <span
                  style={{
                    fontSize: 11,
                    fontWeight: 800,
                    textTransform: 'uppercase',
                    letterSpacing: '0.08em',
                    padding: '3px 10px',
                    borderRadius: 9999,
                    background: 'rgba(255, 32, 184, 0.15)',
                    color: '#FF20B8',
                    border: '1px solid rgba(255, 32, 184, 0.4)',
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 5,
                  }}
                >
                  <Radio size={12} style={{ animation: 'radarPulseBeacon 1.2s infinite' }} />
                  Live Radar Event Dispatch
                </span>
              )}
            </div>

            {/* Headline */}
            <h2
              style={{
                fontSize: 24,
                fontWeight: 800,
                color: '#ffffff',
                lineHeight: 1.3,
                marginBottom: 12,
                letterSpacing: '-0.01em',
              }}
            >
              {synthesisData.headline}
            </h2>

            {/* Executive Synthesis Answer */}
            <p
              style={{
                fontSize: 15,
                color: '#cbd5e1',
                lineHeight: 1.7,
                maxWidth: 920,
                marginBottom: 20,
              }}
            >
              {synthesisData.answer}
            </p>

            {/* Key Takeaways Box */}
            {synthesisData.key_takeaways && synthesisData.key_takeaways.length > 0 && (
              <div
                style={{
                  background: 'rgba(255, 255, 255, 0.03)',
                  border: '1px solid rgba(255, 255, 255, 0.08)',
                  borderRadius: 14,
                  padding: '16px 20px',
                  marginBottom: 20,
                }}
              >
                <div
                  style={{
                    fontSize: 12,
                    fontWeight: 800,
                    textTransform: 'uppercase',
                    letterSpacing: '0.08em',
                    color: '#00E5FF',
                    marginBottom: 10,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                  }}
                >
                  <CheckCircle2 size={14} />
                  Key Intelligence Takeaways
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {synthesisData.key_takeaways.map((takeaway, idx) => (
                    <div
                      key={idx}
                      style={{
                        display: 'flex',
                        alignItems: 'flex-start',
                        gap: 10,
                        fontSize: 13.5,
                        color: '#e2e8f0',
                        lineHeight: 1.5,
                      }}
                    >
                      <span
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          minWidth: 18,
                          height: 18,
                          borderRadius: '50%',
                          background: 'rgba(0, 229, 255, 0.15)',
                          color: '#00E5FF',
                          fontSize: 10,
                          fontWeight: 700,
                          marginTop: 2,
                        }}
                      >
                        {idx + 1}
                      </span>
                      <span>{takeaway}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Suggested Follow-up Topics */}
            {synthesisData.suggested_topics && synthesisData.suggested_topics.length > 0 && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 14 }}>
                <span style={{ fontSize: 12, color: '#64748b', fontWeight: 600 }}>Suggested Follow-ups:</span>
                {synthesisData.suggested_topics.map((topic, i) => (
                  <button
                    key={i}
                    onClick={() => handleTopicClick(topic)}
                    style={{
                      fontSize: 12,
                      padding: '4px 11px',
                      borderRadius: 9999,
                      background: 'rgba(168, 85, 247, 0.1)',
                      border: '1px solid rgba(168, 85, 247, 0.25)',
                      color: '#D8B4FE',
                      cursor: 'pointer',
                      transition: 'all 0.2s ease',
                      display: 'flex',
                      alignItems: 'center',
                      gap: 4,
                    }}
                    onMouseEnter={(e) => {
                      e.currentTarget.style.borderColor = '#00E5FF';
                      e.currentTarget.style.color = '#ffffff';
                      e.currentTarget.style.background = 'rgba(0, 229, 255, 0.15)';
                    }}
                    onMouseLeave={(e) => {
                      e.currentTarget.style.borderColor = 'rgba(168, 85, 247, 0.25)';
                      e.currentTarget.style.color = '#D8B4FE';
                      e.currentTarget.style.background = 'rgba(168, 85, 247, 0.1)';
                    }}
                  >
                    {topic}
                    <ChevronRight size={11} />
                  </button>
                ))}
              </div>
            )}

            {/* Video Suggestions Rail (if available) */}
            {videoRail.length > 0 && (
              <div style={{ marginTop: 22, paddingTop: 18, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
                <VideoRail
                  videos={videoRail}
                  storyId={topArticle?.id}
                  accentColor="#00E5FF"
                  title="Suggested Multi-Angle News Videos"
                  subtitle="Video angles matching your query"
                  onSelectVideo={(vid, idx) => {
                    setModalStory(topArticle);
                    setModalVideoIndex(idx);
                    setIsModalOpen(true);
                  }}
                />
              </div>
            )}
          </section>

          {/* VERIFIED MATCHING STORIES GRID */}
          <section>
            <div className="section-header" style={{ marginBottom: 18 }}>
              <h3 className="section-title">
                {synthesisData.has_estd_articles ? (
                  <>
                    <ShieldCheck size={18} style={{ color: '#10B981' }} />
                    Verified Matching Stories ({synthesisData.articles?.length || 0})
                  </>
                ) : (
                  <>
                    <Flame size={18} style={{ color: '#FFB020' }} />
                    Trending Stories Across ESTD News Wire
                  </>
                )}
              </h3>
              <span className="section-subtitle">
                {synthesisData.has_estd_articles
                  ? 'Grounded articles cross-referenced for this briefing'
                  : 'Related dispatches from active news categories'}
              </span>
            </div>

            {synthesisData.articles && synthesisData.articles.length > 0 ? (
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fill, minmax(360px, 1fr))',
                  gap: 22,
                }}
              >
                {synthesisData.articles.map((story) => (
                  <StoryCard
                    key={story.id}
                    story={story}
                    variant="supporting"
                    onListen={onListen}
                    isSaved={savedStories.some((s) => s.id === story.id)}
                    onToggleSave={onToggleSave}
                    onWatchVideo={(s) => {
                      setModalStory(s);
                      setModalVideoIndex(0);
                      setIsModalOpen(true);
                    }}
                  />
                ))}
              </div>
            ) : (
              <div
                style={{
                  background: '#0D101A',
                  border: '1px solid rgba(255,255,255,0.08)',
                  borderRadius: 14,
                  padding: 32,
                  textAlign: 'center',
                  color: '#94a3b8',
                }}
              >
                No news articles currently stored in this specific subcategory. Try clearing your category filter or exploring another topic above.
              </div>
            )}
          </section>
        </>
      )}

      {/* Video Lightbox Modal */}
      {isModalOpen && modalStory && (
        <VideoModalPlayer
          isOpen={isModalOpen}
          onClose={() => setIsModalOpen(false)}
          story={modalStory}
          initialVideoIndex={modalVideoIndex}
          accentColor={modalStory.categoryMeta?.color || '#00E5FF'}
          isSaved={savedStories.some((s) => s.id === modalStory.id)}
          onToggleSave={onToggleSave}
        />
      )}

      {/* Equalizer and Radar Pulse Animations */}
      <style>{`
        @keyframes eqPulse1 {
          0% { height: 4px; }
          100% { height: 16px; }
        }
        @keyframes eqPulse2 {
          0% { height: 18px; }
          100% { height: 6px; }
        }
        @keyframes eqPulse3 {
          0% { height: 8px; }
          100% { height: 20px; }
        }
      `}</style>
    </div>
  );
}