// TODO: replace with real book APIs (list/pages/audio) — pending later backend tasks

export interface BookPage {
  imageUrl: string;
  text: string;
  audioUrl?: string;
}

export interface Book {
  id: string;
  title: string;
  coverEmoji: string;
  coverColor: string;
  pages: BookPage[];
  createdAt?: string;
  seq?: number;
}

// audioUrl intentionally omitted — TODO: narration audio from AUDIO pipeline stage
export const MOCK_BOOKS: Book[] = [
  {
    id: 'demo',
    title: '핑핑이의 모험',
    coverEmoji: '🐧',
    coverColor: '#FF8A80',
    pages: [
      { imageUrl: '/placeholder/page1.svg', text: '숲속 마을에 꼬마 펭귄 핑핑이가 살았어요.' },
      { imageUrl: '/placeholder/page2.svg', text: '어느 날 핑핑이는 반짝이는 파란 강을 발견했어요. "우와, 저기 가 보자!"' },
      { imageUrl: '/placeholder/page3.svg', text: '핑핑이는 용감하게 첨벙! 뛰어들었고, 새 친구 물고기 방울이를 만났답니다.' },
    ],
  },
];

export function getBook(id: string): Book | undefined {
  return MOCK_BOOKS.find((b) => b.id === id);
}
