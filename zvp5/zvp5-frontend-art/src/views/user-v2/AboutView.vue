<script setup lang="ts">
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
  <div class="yg-v2-page phx phx-about">
    <header class="phx-head" style="--phx-i: 0">
      <div class="phx-head__copy">
        <p class="phx-head__eyebrow">About · ZVMS</p>
        <h1 class="phx-head__title">{{ t('nav.about') }}</h1>
        <p class="phx-head__lead">{{ t('about.alternative') }}</p>
      </div>
      <span class="phx-head__index" aria-hidden="true">04</span>
    </header>

    <section class="phx-panel phx-about__board" style="--phx-i: 1" aria-labelledby="about-title">
      <div class="phx-about__mark" aria-hidden="true">
        <img
          class="phx-about__logo"
          :src="staticAssetUrl('pwa-192x192.png')"
          alt=""
        />
      </div>
      <div class="phx-about__copy">
        <p class="phx-about__kicker">Volunteer System</p>
        <h2 id="about-title" class="phx-about__name">镇海中学义工平台</h2>
        <p class="phx-about__bio">{{ t('about.bio') }}</p>
      </div>
      <dl class="phx-about__specs">
        <div class="phx-about__spec phx-about__spec--version">
          <dt>Version</dt>
          <dd>
            <span class="phx-about__spec-zh">版本</span>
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
    </section>

    <section
      class="phx-panel phx-about__docs"
      style="--phx-i: 2"
      aria-labelledby="about-license-title"
    >
      <div class="phx-panel__head">
        <span class="phx-panel__code" aria-hidden="true">DOC</span>
        <h2 id="about-license-title" class="phx-panel__title">关于本项目</h2>
      </div>
      <div class="phx-panel__body">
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
      </div>
    </section>
  </div>
</template>
