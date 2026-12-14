import type { ReactNode } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AppProvider, useApp } from './lib/store';
import { PARENT_GATE_ENABLED } from './lib/config';
import Login from './screens/Login';
import Signup from './screens/Signup';
import ChildSelect from './screens/ChildSelect';
import C01_Home from './screens/C01_Home';
import C02_DrawUpload from './screens/C02_DrawUpload';
import C03_TellStory from './screens/C03_TellStory';
import C09_PickArtwork from './screens/C09_PickArtwork';
import C04_Magic from './screens/C04_Magic';
import C05_BookViewer from './screens/C05_BookViewer';
import C06_Listen from './screens/C06_Listen';
import C07_Bookshelf from './screens/C07_Bookshelf';
import C08_Chapters from './screens/C08_Chapters';
import ParentLayout from './screens/parent/ParentLayout';
import PGate from './screens/parent/PGate';
import P01_Children from './screens/parent/P01_Children';
import P02_Safety from './screens/parent/P02_Safety';
import PBible from './screens/parent/PBible';
import P06_Books from './screens/parent/P06_Books';
import P07_Artworks from './screens/parent/P07_Artworks';
import P05_Approvals from './screens/parent/P05_Approvals';
import GiftView from './screens/GiftView';

function Guard({ children }: { children: ReactNode }) {
  const { token, currentChild } = useApp();
  if (!token) return <Navigate to="/login" replace />;
  if (!currentChild) return <Navigate to="/children" replace />;
  return children;
}

function AuthOnly({ children }: { children: ReactNode }) {
  const { token } = useApp();
  if (!token) return <Navigate to="/login" replace />;
  return children;
}

function ParentGuard({ children }: { children: ReactNode }) {
  const { token, isParentActive } = useApp();
  if (!token) return <Navigate to="/login" replace />;
  if (PARENT_GATE_ENABLED && !isParentActive()) return <Navigate to="/parent/gate" replace />;
  return children;
}

function App() {
  return (
    <AppProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />
          {/* Signup — intentionally outside auth guards */}
          <Route path="/signup" element={<Signup />} />
          {/* Public gift viewer — intentionally outside auth guards (share_view token in URL) */}
          <Route path="/gift/:token" element={<GiftView />} />
          <Route
            path="/children"
            element={
              <AuthOnly>
                <ChildSelect />
              </AuthOnly>
            }
          />
          <Route
            path="/"
            element={
              <Guard>
                <C01_Home />
              </Guard>
            }
          />
          <Route
            path="/draw"
            element={
              <Guard>
                <C02_DrawUpload />
              </Guard>
            }
          />
          <Route
            path="/tell"
            element={
              <Guard>
                <C03_TellStory />
              </Guard>
            }
          />
          <Route
            path="/reuse"
            element={
              <Guard>
                <C09_PickArtwork />
              </Guard>
            }
          />
          <Route
            path="/magic"
            element={
              <Guard>
                <C04_Magic />
              </Guard>
            }
          />
          <Route
            path="/chapters/:jobId"
            element={
              <Guard>
                <C08_Chapters />
              </Guard>
            }
          />
          <Route
            path="/book/:bookId"
            element={
              <Guard>
                <C05_BookViewer />
              </Guard>
            }
          />
          <Route
            path="/listen/:bookId"
            element={
              <Guard>
                <C06_Listen />
              </Guard>
            }
          />
          <Route
            path="/shelf"
            element={
              <Guard>
                <C07_Bookshelf />
              </Guard>
            }
          />
          <Route path="/parent/gate" element={<AuthOnly><PGate /></AuthOnly>} />
          <Route path="/parent" element={<ParentGuard><ParentLayout /></ParentGuard>}>
            <Route index element={<Navigate to="/parent/children" replace />} />
            <Route path="children" element={<P01_Children />} />
            <Route path="children/:id/safety" element={<P02_Safety />} />
            <Route path="children/:id/characters" element={<PBible />} />
            <Route path="books" element={<P06_Books />} />
            <Route path="artworks" element={<P07_Artworks />} />
            <Route path="approvals" element={<P05_Approvals />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </AppProvider>
  );
}

export default App;
