<script setup lang="ts">
import ArtHeader from '@/components/art/ArtHeader.vue'
import ArtPanel from '@/components/art/ArtPanel.vue'
import { ElCollapse } from 'element-plus/es/components/collapse/index.mjs'
import { ElCollapseItem } from 'element-plus/es/components/collapse/index.mjs'
import { useHeaderStore } from '@/stores/header'
import { useI18n } from 'vue-i18n'
import api from '@/api'
import { onMounted, ref } from 'vue'
import { staticAssetUrl } from '@/utils/staticAssets'

const { t } = useI18n()
const header = useHeaderStore()
const version = ref('—')

onMounted(async () => {
  const value = await api.version.getVersion()
  if (value) version.value = value
})

header.setHeader(t('nav.about'))
</script>

<template>
  <div class="art-page">
    <ArtHeader catalogue="04" eyebrow="About · ZVMS" :title="t('nav.about')" :lead="t('about.alternative')" />

    <ArtPanel code="MUSE" title-id="about-title" title="镇海中学义工平台" class="phx-about__board">
      <div class="phx-about__mark" aria-hidden="true">
        <img class="phx-about__logo" :src="staticAssetUrl('pwa-192x192.png')" alt="" />
      </div>
      <div class="phx-about__copy">
        <p class="phx-about__kicker">Volunteer System</p>
        <p class="phx-about__bio">{{ t('about.bio') }}</p>
      </div>
      <dl class="phx-about__specs">
        <div class="phx-about__spec phx-about__spec--version">
          <dt>Version</dt>
          <dd>
            <span class="phx-about__spec-zh">{{ t('about.version') }}</span>
            <b>{{ version }}</b>
          </dd>
        </div>
        <div class="phx-about__spec">
          <dt>License</dt>
          <dd>{{ t('about.license') }}</dd>
        </div>
        <div class="phx-about__spec">
          <dt>Since</dt>
          <dd><b>2018</b></dd>
        </div>
      </dl>
    </ArtPanel>

    <ArtPanel code="DOC" title-id="about-license-title" title="关于本项目" class="phx-about__docs">
      <p class="phx-about__credit">
        © 2018–2026 {{ t('about.footer') }} · {{ t('about.license') }}
      </p>
      <ElCollapse class="phx-about__collapse">
        <ElCollapseItem :title="t('about.repository.license')" name="license">
          <p>{{ t('about.license') }}</p>
        </ElCollapseItem>
        <ElCollapseItem :title="t('about.privacy.title')" name="privacy">
          <p>{{ t('about.privacy.content') }}</p>
        </ElCollapseItem>
      </ElCollapse>
    </ArtPanel>
  </div>
</template>
