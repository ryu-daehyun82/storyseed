import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5200,
    host: '127.0.0.1', // 기본값 localhost가 이 머신에서 IPv6 ::1로만 바인딩되어 127.0.0.1 접속이 실패하므로 IPv4 루프백을 명시
    allowedHosts: true, // ngrok 등 외부 호스트 허용 (dev 데모용)
    proxy: {
      '/api': {
        target: 'http://localhost:8901',
        // changeOrigin을 끄면 FastAPI의 슬래시 307 Location이 5200(same-origin)으로 유지되어
        // 브라우저가 Authorization 헤더를 보존한다
        changeOrigin: false,
        configure: (proxy) => {
          // changeOrigin:false는 Host만 보존할 뿐 scheme은 보존하지 못한다.
          // ngrok(HTTPS) 뒤에서는 FastAPI가 Location: http://... 를 만들어
          // 브라우저가 mixed content로 차단해버린다.
          // x-forwarded-proto를 넘겨 uvicorn --proxy-headers가 https로 복원하게 한다.
          proxy.on('proxyReq', (proxyReq) => {
            proxyReq.setHeader('x-forwarded-proto', 'https');
          });
        },
      },
      '/ws': {
        target: 'http://localhost:8901',
        ws: true,
        changeOrigin: true,
      },
    },
  },
  preview: {
    port: 5200,
  },
});
