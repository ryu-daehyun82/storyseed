// TODO: 백엔드 outline API 미구현 — 404/501/네트워크 실패 시 이 mock으로 폴백 (데모 연속성)

export type Beat = '기' | '승' | '전' | '결';
export type InterventionBy = 'child' | 'parent';

export interface ChapterOption {
  id: string;
  label: string;
  emoji: string;
}

export interface OutlineChapter {
  index: number;
  title: string;
  summary: string;
  beat: Beat;
  options: ChapterOption[];
}

export interface OutlineResponse {
  status: 'awaiting_input' | 'confirmed';
  chapters: OutlineChapter[];
}

export interface Intervention {
  chapter_index: number;
  choice_id: string | null;
  text: string | null;
  by: InterventionBy;
}

export const BEAT_EMOJI: Record<Beat, string> = {
  기: '🌱',
  승: '🌿',
  전: '🔥',
  결: '🌟',
};

export const MOCK_OUTLINE: OutlineResponse = {
  status: 'awaiting_input',
  chapters: [
    {
      index: 0,
      title: '작은 핑핑',
      summary: '핑핑이 처음으로 엄마 곁을 떠나 모험을 시작해요',
      beat: '기',
      options: [
        { id: 'a', label: '혼자 가볼까?', emoji: '🐧' },
        { id: 'b', label: '친구를 찾을까?', emoji: '🔍' },
        { id: 'c', label: '엄마께 물어볼까?', emoji: '💭' },
      ],
    },
    {
      index: 1,
      title: '딸기 언덕',
      summary: '핑핑이 딸기 언덕에서 새 친구를 만나요',
      beat: '승',
      options: [
        { id: 'a', label: '인사해볼까?', emoji: '👋' },
        { id: 'b', label: '숨어볼까?', emoji: '🙈' },
      ],
    },
    {
      index: 2,
      title: '눈보라',
      summary: '갑자기 눈보라가 몰아쳐 길을 잃고 말아요',
      beat: '전',
      options: [
        { id: 'a', label: '용감히 갈까?', emoji: '💪' },
        { id: 'b', label: '도와줄까?', emoji: '🆘' },
        { id: 'c', label: '잠시 쉴까?', emoji: '⛄' },
      ],
    },
    {
      index: 3,
      title: '별빛 귀환',
      summary: '별빛을 따라 무사히 집으로 돌아와요',
      beat: '결',
      options: [
        { id: 'a', label: '별님께 인사할까?', emoji: '✨' },
        { id: 'b', label: '친구들과 파티할까?', emoji: '🎉' },
      ],
    },
  ],
};
