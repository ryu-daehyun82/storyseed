import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import type { ApiError, BibleCharacter, CharacterCanonResponse } from '../../lib/api';
import {
  createCharacter,
  deleteCharacterImage,
  getBible,
  retireCharacter,
  updateCharacterCanon,
  updateCharacterMutable,
  uploadCharacterImages
} from '../../lib/api';
import { useApp } from '../../lib/store';

type KvRow = { key: string; value: string };

const IMMUTABLE_PRESETS = ['종', '색', '크기', '특징적 외형'];
const MUTABLE_PRESETS = ['성격', '좋아하는 것', '싫어하는 것', '친구', '말버릇'];
const MAX_REF_IMAGES = 5;

const ORIGIN_LABELS: Record<string, string> = {
  speech: '아이가 말한 이름',
  vision: '그림에서 추측',
  manual: '부모가 등록',
  preset: '기본 캐릭터',
  legacy: '이전에 등록됨'
};

function originLabel(origin?: string | null): string {
  if (!origin || !ORIGIN_LABELS[origin]) {
    return '출처 미상';
  }
  return ORIGIN_LABELS[origin];
}

function toRows(obj: Record<string, unknown>): KvRow[] {
  return Object.entries(obj).map(([key, value]) => ({
    key,
    value: typeof value === 'string' ? value : JSON.stringify(value)
  }));
}

function fromRows(rows: KvRow[]): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const row of rows) {
    const key = row.key.trim();
    const value = row.value.trim();
    if (key === '') continue;
    result[key] = value;
  }
  return result;
}

function KvEditor({
  rows,
  onChange,
  presets,
  disabled = false
}: {
  rows: KvRow[];
  onChange: (rows: KvRow[]) => void;
  presets: string[];
  disabled?: boolean;
}) {
  const updateRow = (index: number, field: 'key' | 'value', value: string) => {
    onChange(rows.map((row, i) => (i === index ? { ...row, [field]: value } : row)));
  };

  const removeRow = (index: number) => {
    onChange(rows.filter((_, i) => i !== index));
  };

  const addPreset = (preset: string) => {
    if (rows.some((row) => row.key === preset)) return;
    onChange([...rows, { key: preset, value: '' }]);
  };

  return (
    <div>
      <div className="parent-tag-row">
        {presets.map((preset) => (
          <button
            key={preset}
            type="button"
            className="parent-tag"
            disabled={disabled || rows.some((row) => row.key === preset)}
            onClick={() => addPreset(preset)}
          >
            {preset}
          </button>
        ))}
      </div>
      {rows.map((row, index) => (
        <div key={index} className="parent-card-row" style={{ gap: '8px', marginBottom: '8px' }}>
          <input
            className="parent-field"
            style={{ flex: '0 0 35%' }}
            placeholder="항목"
            value={row.key}
            disabled={disabled}
            onChange={(e) => updateRow(index, 'key', e.target.value)}
          />
          <input
            className="parent-field"
            style={{ flex: 1 }}
            placeholder="값"
            value={row.value}
            disabled={disabled}
            onChange={(e) => updateRow(index, 'value', e.target.value)}
          />
          <button
            type="button"
            className="parent-btn ghost"
            disabled={disabled}
            onClick={() => removeRow(index)}
          >
            삭제
          </button>
        </div>
      ))}
      <button
        type="button"
        className="parent-btn ghost"
        disabled={disabled}
        onClick={() => onChange([...rows, { key: '', value: '' }])}
      >
        + 항목 추가
      </button>
    </div>
  );
}

interface EditPanelProps {
  character: BibleCharacter;
  childId: string;
  onCancel: () => void;
  onSaved: (updated: BibleCharacter) => void;
  onNotice: (message: string) => void;
}

function EditPanel({ character, childId, onCancel, onSaved, onNotice }: EditPanelProps) {
  const { parentToken, isParentActive, setParentToken } = useApp();
  const navigate = useNavigate();

  const [name, setName] = useState(character.name);
  const [kind, setKind] = useState(character.kind ?? '');
  const [immutableRows, setImmutableRows] = useState<KvRow[]>(toRows(character.immutable));
  const [mutableRows, setMutableRows] = useState<KvRow[]>(toRows(character.mutable));
  const [refImageUrls, setRefImageUrls] = useState<string[]>(character.ref_image_urls ?? []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [fileInputKey, setFileInputKey] = useState(0);

  const immutableChanged = JSON.stringify(fromRows(immutableRows)) !== JSON.stringify(character.immutable);
  const mutableChanged = JSON.stringify(fromRows(mutableRows)) !== JSON.stringify(character.mutable);
  const nameChanged = name.trim() !== character.name;
  const kindChanged = kind.trim() !== (character.kind ?? '');
  const anythingChanged = immutableChanged || mutableChanged || nameChanged || kindChanged;

  const handleSave = async () => {
    if (!anythingChanged) {
      onCancel();
      return;
    }

    setBusy(true);
    setError('');

    try {
      // 가변 정보만 바뀌었으면 일반 토큰 PATCH로 충분하다.
      if (mutableChanged && !immutableChanged && !nameChanged && !kindChanged) {
        const updated = await updateCharacterMutable(childId, character.id, fromRows(mutableRows));
        onSaved(updated);
        onCancel();
        return;
      }

      // 불변 특징/이름/종류 변경은 부모 모드(parent_full)가 필요하다.
      if (!parentToken || !isParentActive()) {
        navigate('/parent/gate');
        return;
      }

      const patch: {
        name?: string;
        kind?: string | null;
        immutable?: Record<string, unknown>;
        mutable?: Record<string, unknown>;
      } = {};
      if (nameChanged) patch.name = name.trim();
      if (kindChanged) patch.kind = kind.trim() || null;
      if (immutableChanged) patch.immutable = fromRows(immutableRows);
      if (mutableChanged) patch.mutable = fromRows(mutableRows);

      const response: CharacterCanonResponse = await updateCharacterCanon(
        childId,
        character.id,
        patch,
        parentToken
      );
      if (response.snapshot_version !== null) {
        onNotice(`설정을 저장했어요. (이전 설정은 v${response.snapshot_version}으로 보관돼요)`);
      }
      onSaved(response);
      onCancel();
    } catch (err) {
      const apiErr = err as ApiError;
      if (apiErr.status === 401) {
        setParentToken(null);
        navigate('/parent/gate');
      } else {
        setError('저장에 실패했어요.');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteImage = async (index: number) => {
    if (!parentToken || !isParentActive()) {
      navigate('/parent/gate');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const response = await deleteCharacterImage(childId, character.id, index, parentToken);
      setRefImageUrls(response.ref_image_urls);
    } catch (err) {
      const apiErr = err as ApiError;
      if (apiErr.status === 401) {
        setParentToken(null);
        navigate('/parent/gate');
      } else {
        setError('사진 삭제에 실패했어요.');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleUpload = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setBusy(true);
    setError('');
    try {
      const response = await uploadCharacterImages(childId, character.id, Array.from(files));
      setRefImageUrls(response.ref_image_urls);
      setFileInputKey((k) => k + 1);
    } catch {
      setError('사진 업로드에 실패했어요. (최대 5장, 이미지 파일만 가능)');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="parent-card" style={{ marginTop: '8px', padding: '16px' }}>
      {error && <div className="parent-error">{error}</div>}
      <div className="parent-label">이름</div>
      <input
        className="parent-field"
        value={name}
        disabled={busy}
        onChange={(e) => setName(e.target.value)}
      />
      <div className="parent-label">종류</div>
      <input
        className="parent-field"
        value={kind}
        disabled={busy}
        placeholder="예: 동물, 사람, 로봇"
        onChange={(e) => setKind(e.target.value)}
      />

      <div className="parent-label">불변 특징</div>
      <div className="parent-hint" style={{ marginBottom: '8px' }}>
        ⚠️ 이야기 일관성에 영향을 줍니다. 변경하면 이전 책과 모습이 달라질 수 있어요.
      </div>
      <KvEditor
        rows={immutableRows}
        onChange={setImmutableRows}
        presets={IMMUTABLE_PRESETS}
        disabled={busy}
      />

      <div className="parent-label">성격 등 가변 정보</div>
      <div className="parent-hint" style={{ marginBottom: '8px' }}>
        이야기마다 자연스럽게 변할 수 있는 정보예요.
      </div>
      <KvEditor
        rows={mutableRows}
        onChange={setMutableRows}
        presets={MUTABLE_PRESETS}
        disabled={busy}
      />

      <div className="parent-label">참고 사진</div>
      <div className="parent-hint" style={{ marginBottom: '8px' }}>
        최대 5장까지 등록할 수 있어요. 캐릭터의 모습을 일관되게 유지하는 데 사용돼요.
      </div>
      <div className="parent-tag-row" style={{ marginBottom: '8px' }}>
        {refImageUrls.map((url, index) => (
          <div key={url} style={{ position: 'relative', display: 'inline-block' }}>
            <img
              src={url}
              alt={`참고 사진 ${index + 1}`}
              style={{ width: '72px', height: '72px', objectFit: 'cover', borderRadius: '8px' }}
            />
            <button
              type="button"
              aria-label={`참고 사진 ${index + 1} 삭제`}
              disabled={busy}
              onClick={() => handleDeleteImage(index)}
              style={{
                position: 'absolute',
                top: '-6px',
                right: '-6px',
                background: '#e11d48',
                color: '#fff',
                border: 'none',
                borderRadius: '50%',
                width: '22px',
                height: '22px',
                cursor: 'pointer',
                fontSize: '12px',
                lineHeight: '22px',
                padding: 0
              }}
            >
              ×
            </button>
          </div>
        ))}
      </div>
      {refImageUrls.length < MAX_REF_IMAGES ? (
        <>
          <button
            type="button"
            className="parent-btn ghost"
            disabled={busy}
            onClick={() => document.getElementById(`ref-image-input-${character.id}`)?.click()}
          >
            사진 추가
          </button>
          <input
            id={`ref-image-input-${character.id}`}
            key={fileInputKey}
            type="file"
            accept="image/*"
            multiple
            style={{ display: 'none' }}
            onChange={(e) => handleUpload(e.target.files)}
          />
        </>
      ) : (
        <div className="parent-hint">사진이 5장 모두 등록되었어요.</div>
      )}

      <div style={{ marginTop: '16px', display: 'flex', gap: '8px' }}>
        <button type="button" className="parent-btn primary" disabled={busy} onClick={handleSave}>
          저장
        </button>
        <button type="button" className="parent-btn ghost" disabled={busy} onClick={onCancel}>
          취소
        </button>
      </div>
    </div>
  );
}

interface CreateFormProps {
  childId: string;
  onCancel: () => void;
  onCreated: (character: BibleCharacter) => void;
}

function CreateForm({ childId, onCancel, onCreated }: CreateFormProps) {
  const [name, setName] = useState('');
  const [kind, setKind] = useState('');
  const [immutableRows, setImmutableRows] = useState<KvRow[]>([]);
  const [mutableRows, setMutableRows] = useState<KvRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const handleCreate = async () => {
    if (!name.trim()) return;
    setBusy(true);
    setError('');
    try {
      const data: {
        name: string;
        kind?: string | null;
        immutable?: Record<string, unknown>;
        mutable?: Record<string, unknown>;
      } = {
        name: name.trim(),
        kind: kind.trim() || null
      };
      const immutable = fromRows(immutableRows);
      const mutable = fromRows(mutableRows);
      if (Object.keys(immutable).length > 0) data.immutable = immutable;
      if (Object.keys(mutable).length > 0) data.mutable = mutable;
      const created = await createCharacter(childId, data);
      onCreated(created);
    } catch (err) {
      const apiErr = err as ApiError;
      if (apiErr.status === 409) {
        setError('같은 이름의 캐릭터가 이미 있어요.');
      } else {
        setError('캐릭터 생성에 실패했어요.');
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="parent-card" style={{ marginBottom: '16px', padding: '16px' }}>
      {error && <div className="parent-error">{error}</div>}
      <div className="parent-label">이름 (필수)</div>
      <input
        className="parent-field"
        value={name}
        disabled={busy}
        onChange={(e) => setName(e.target.value)}
      />
      <div className="parent-label">종류</div>
      <input
        className="parent-field"
        value={kind}
        disabled={busy}
        placeholder="예: 동물, 사람, 로봇"
        onChange={(e) => setKind(e.target.value)}
      />

      <div className="parent-label">불변 특징</div>
      <div className="parent-hint" style={{ marginBottom: '8px' }}>
        ⚠️ 이야기 일관성에 영향을 줍니다. 변경하면 이전 책과 모습이 달라질 수 있어요.
      </div>
      <KvEditor
        rows={immutableRows}
        onChange={setImmutableRows}
        presets={IMMUTABLE_PRESETS}
        disabled={busy}
      />

      <div className="parent-label">성격 등 가변 정보</div>
      <div className="parent-hint" style={{ marginBottom: '8px' }}>
        이야기마다 자연스럽게 변할 수 있는 정보예요.
      </div>
      <KvEditor
        rows={mutableRows}
        onChange={setMutableRows}
        presets={MUTABLE_PRESETS}
        disabled={busy}
      />
      <div style={{ marginTop: '16px', display: 'flex', gap: '8px' }}>
        <button type="button" className="parent-btn primary" disabled={busy || name.trim() === ''} onClick={handleCreate}>만들기</button>
        <button type="button" className="parent-btn ghost" disabled={busy} onClick={onCancel}>취소</button>
      </div>
    </div>
  );
}

export default function PBible() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { parentToken, isParentActive, setParentToken } = useApp();

  const [characters, setCharacters] = useState<BibleCharacter[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    getBible(id)
      .then((bible) => {
        if (!cancelled) {
          setCharacters(bible.characters);
          setLoading(false);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setError('캐릭터 목록을 불러오지 못했어요.');
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [id]);

  const handleRetire = async (charId: string) => {
    if (!id) return;
    if (!parentToken || !isParentActive()) {
      navigate('/parent/gate');
      return;
    }
    setBusy(true);
    setError('');
    try {
      await retireCharacter(id, charId, parentToken);
      setCharacters((prev) => prev.filter((c) => c.id !== charId));
      setConfirmingId(null);
    } catch (err) {
      const apiErr = err as ApiError;
      if (apiErr.status === 401) {
        setParentToken(null);
        navigate('/parent/gate');
      } else {
        setError('은퇴 처리에 실패했어요.');
      }
    } finally {
      setBusy(false);
    }
  };

  if (!id) return null;

  return (
    <div>
      <div className="parent-title">캐릭터 도감</div>
      <div className="parent-subtitle">아이의 이야기 속 단골 캐릭터를 관리해요.</div>
      <div className="parent-hint">여기 있는 캐릭터가 새 이야기의 출연진이에요. 그림 분석이 추측한 이름은 자동으로 등록되지 않아요.</div>
      <div>
        <button className="parent-btn ghost" onClick={() => navigate('/parent/children')} style={{ marginBottom: '16px' }}>
          ← 자녀 목록
        </button>
        <button
          className="parent-btn primary"
          style={{ marginBottom: '16px', marginLeft: '8px' }}
          disabled={busy}
          onClick={() => setCreating((v) => !v)}
        >
          + 새 캐릭터 만들기
        </button>
      </div>

      {error && <div className="parent-error">{error}</div>}
      {notice && <div className="parent-hint">{notice}</div>}

      {creating && (
        <CreateForm
          childId={id}
          onCancel={() => setCreating(false)}
          onCreated={(c) => {
            setCharacters((prev) => [c, ...prev]);
            setCreating(false);
          }}
        />
      )}

      {loading ? (
        <div className="parent-hint">불러오는 중...</div>
      ) : characters.length === 0 ? (
        <div className="parent-empty">아직 등록된 캐릭터가 없어요. 아이가 이름을 말하거나, '+ 새 캐릭터 만들기'로 직접 추가해 주세요.</div>
      ) : (
        <div className="parent-list">
          {characters.map((char) => (
            <div key={char.id} className="parent-card">
              <div className="parent-card-row">
                <span className="parent-avatar">🎭</span>
                <div style={{ flex: 1 }}>
                  <strong>{char.name}</strong>
                  <div className="parent-hint">{char.kind}</div>
                  <div className="parent-tag-row">
                    <span className="parent-tag">{originLabel(char.origin)}</span>
                  </div>
                </div>
                <button
                  className="parent-btn"
                  disabled={busy}
                  onClick={() => setEditingId((prev) => (prev === char.id ? null : char.id))}
                >
                  편집
                </button>
                <button className="parent-btn danger" disabled={busy} onClick={() => setConfirmingId(char.id)}>
                  은퇴
                </button>
              </div>
              {Object.keys(char.immutable).length > 0 && (
                <div className="parent-tag-row">
                  {Object.entries(char.immutable).map(([key, value]) => (
                    <span key={key} className="parent-tag">
                      {key}: {String(value)}
                    </span>
                  ))}
                </div>
              )}
              {confirmingId === char.id && (
                <div className="parent-inline-confirm">
                  <span>'{char.name}' 캐릭터를 은퇴시킬까요? 앞으로 새 이야기에 나오지 않아요.</span>
                  <button className="parent-btn danger" disabled={busy} onClick={() => handleRetire(char.id)}>
                    은퇴시키기
                  </button>
                  <button className="parent-btn ghost" disabled={busy} onClick={() => setConfirmingId(null)}>
                    취소
                  </button>
                </div>
              )}
              {editingId === char.id && (
                <EditPanel
                  character={char}
                  childId={id}
                  onCancel={() => setEditingId(null)}
                  onSaved={(updated) =>
                    setCharacters((prev) => prev.map((c) => (c.id === updated.id ? updated : c)))
                  }
                  onNotice={setNotice}
                />
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
