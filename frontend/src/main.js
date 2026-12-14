import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
// 只注册以字符串名引用的图标（MainLayout 菜单 + Dashboard 统计卡，共 19 个）；
// 其余视图已具名导入图标。全量 `import * as ElIcons` 会把数百个图标打进产物。
// 新增字符串图标时必须同步加入下表（backend/tests 有校验用例）。
import {
  ChatDotRound, ChatLineSquare, Connection, DataLine, Filter, FolderOpened,
  Lock, Message, Monitor, Plus, Pointer, Postcard, Promotion, Setting, Star,
  TrendCharts, User, UserFilled, VideoCamera,
} from '@element-plus/icons-vue'
import App from './App.vue'
import router from './router'
import './style.css'

const stringIcons = {
  ChatDotRound, ChatLineSquare, Connection, DataLine, Filter, FolderOpened,
  Lock, Message, Monitor, Plus, Pointer, Postcard, Promotion, Setting, Star,
  TrendCharts, User, UserFilled, VideoCamera,
}

const app = createApp(App)
for (const [k, v] of Object.entries(stringIcons)) app.component(k, v)
app.use(createPinia())
app.use(router)
app.use(ElementPlus, { size: 'default' })
app.mount('#app')
