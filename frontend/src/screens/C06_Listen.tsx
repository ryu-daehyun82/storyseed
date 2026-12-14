import { useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useBook } from '../lib/useBook';

export default function C06_Listen() {
  const { bookId } = useParams();
  const { book, loading } = useBook(bookId);
  const navigate = useNavigate();
  const [page, setPage] = useState(0);
  const [playing, setPlaying] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const stopAll = () => {
    audioRef.current?.pause();
    audioRef.current = null;
    window.speechSynthesis.cancel();
    setPlaying(false);
  };

  const playPage = (idx: number) => {
    if (!book) return;
    // stop current first
    audioRef.current?.pause();
    audioRef.current = null;
    window.speechSynthesis.cancel();

    const pg = book.pages[idx];
    if (!pg) return;
    setPlaying(true);

    const onEnd = () => {
      if (idx < book.pages.length - 1) {
        setPage(idx + 1);
        playPage(idx + 1);
      } else {
        setPlaying(false);
      }
    };

    if (pg.audioUrl) {
      const a = new Audio(pg.audioUrl);
      audioRef.current = a;
      a.onended = onEnd;
      a.play().catch(() => setPlaying(false));
    } else {
      // TODO: real narration audio from backend — TTS fallback for now
      const u = new SpeechSynthesisUtterance(pg.text);
      u.lang = 'ko-KR';
      u.rate = 0.9;
      u.onend = onEnd;
      window.speechSynthesis.speak(u);
    }
  };

  const toggle = () => {
    if (playing) {
      stopAll();
    } else {
      playPage(page);
    }
  };

  useEffect(() => {
    return () => {
      window.speechSynthesis.cancel();
      audioRef.current?.pause();
    };
  }, []);

  if (loading) return <div className="screen"><div className="screen-center"><p className="page-text">불러오는 중...</p></div></div>;
  if (!book) return null;

  return (
    <div className="screen">
      <div className="top-bar">
        <button
          className="btn btn-back"
          aria-label="뒤로"
          onClick={() => navigate(`/book/${book.id}`)}
        >
          ⬅️
        </button>
        <span className="page-count">{page + 1} / {book.pages.length}</span>
      </div>

      <div className="book-page fade-in" key={page}>
        <img
          className="book-img"
          src={book.pages[page]?.imageUrl}
          alt=""
        />
        <p className={playing ? 'page-text reading' : 'page-text'}>
          {book.pages[page]?.text}
        </p>
      </div>

      <div className="screen-center" style={{ flex: '0 0 auto', paddingBottom: '8px' }}>
        <button
          className={playing ? 'btn btn-round-xl btn-peach pulse' : 'btn btn-round-xl btn-peach'}
          aria-label={playing ? '멈추기' : '들려줘'}
          onClick={toggle}
        >
          {playing ? '⏸️' : '▶️'}
        </button>
      </div>
    </div>
  );
}
