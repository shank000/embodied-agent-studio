// Preview transport only. Native observation images and proof/recording JPEGs
// stay byte-identical. Normal/unknown links retain original 30 FPS and no byte cap.
export function supportsPreviewDelivery(capability) {
  return capability?.version === 1 && capability?.fps === true && capability?.max_kbps === true;
}

export function previewDeliveryProfile(connection, capability) {
  if (!supportsPreviewDelivery(capability)) return {fps: 30, maxKbps: null};
  if (['slow-2g', '2g'].includes(connection?.effectiveType)) return {fps: 1, maxKbps: 128};
  const downlink = Number(connection?.downlink);
  if (connection?.saveData || connection?.effectiveType === '3g' ||
      (Number.isFinite(downlink) && downlink > 0 && downlink < 2)) {
    return {fps: 3, maxKbps: 512};
  }
  return {fps: 30, maxKbps: null};
}

export function previewDeliveryMetadata(profile) {
  return {
    profile: profile.maxKbps == null ? 'normal' : profile.maxKbps <= 128 ? 'very-low-bandwidth' : profile.maxKbps <= 512 ? 'data-saving' : 'bounded',
    fpsCeiling: profile.fps,
    kbpsCeiling: profile.maxKbps,
  };
}

export function previewDeliveryDescription(profile, capability) {
  const name = profile.maxKbps == null ? '原始' : profile.maxKbps <= 128 ? '极低带宽' : profile.maxKbps <= 512 ? '省流量' : '均衡';
  const rate = profile.maxKbps == null ? '无额外码率上限' : profile.maxKbps >= 1000 ? `${profile.maxKbps / 1000} Mbps` : `${profile.maxKbps} kbps`;
  const compatibility = supportsPreviewDelivery(capability) ? '' : ' 当前后端未声明预览限流能力，保持原始传输。';
  return `主视图预览：${name}；传输上限 ${profile.fps} 帧/秒、${rate}。实际预览帧率取决于网络和图像大小，与仿真 FPS 不同；不改变物理步长、观察或录制质量。${compatibility}`;
}
