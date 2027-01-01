<template>
  <section class="apps-hub ui-surface" data-testid="simulation-apps-hub">
    <header class="apps-hub__header">
      <div>
        <h1>仿真 App</h1>
        <p>浏览、上传并运行工程师自研与第三方接入的仿真应用及计算工具。</p>
      </div>
    </header>
    <p class="apps-hub__empty">应用广场与三卡片上传模块正在加载。</p>
  </section>
</template>

<style scoped>
.apps-hub {
  display: grid;
  gap: 14px;
  padding: 22px 24px;
}

.apps-hub__header h1 {
  margin: 0;
  font-size: 24px;
}

.apps-hub__header p,
.apps-hub__empty {
  margin: 6px 0 0;
  color: var(--portal-muted);
  font-size: 13.5px;
}
</style>
