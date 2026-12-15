/** Tailwind 本地构建配置：仅首页使用，替代运行时 CDN JIT。 */
module.exports = {
  content: [
    './templates/index.html',
    './templates/_navbar.html',
    './static/js/components.js',
    './static/js/page/index.js',
    './static/js/page/_navbar.js',
    './static/js/v5-sync.js',
    './static/js/ux-enhancements.js',
    './static/js/ui-polish.js',
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'sans-serif'],
        quicksand: ['Quicksand', 'Inter', 'sans-serif'],
      },
      colors: {
        dark: { 900: '#0e0e12', 800: '#121216', 700: '#0b0d14', 600: '#222228' },
      },
    },
  },
  corePlugins: { preflight: true },
  plugins: [],
};