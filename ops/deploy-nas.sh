#!/bin/bash
# 开发部署：把程序文件热替换进已安装的 GameVault，再重启应用（先备份数据库）。
#
# 为什么不走 uninstall + install-fpk：
#   - 应用带卸载向导后，命令行 uninstall 会被拒绝（只能在网页里卸载）；
#   - install-fpk 对已安装的应用不会升级；
#   - 卸载 / 重装会让玩家掉盘。热替换只重启 Web 服务，LIO 导出不动，玩家不掉线。
# 首次安装（应用还不存在时）才走 install-fpk，管理密码用本机保存的 ~/.config/gamevault/admin-password。
#
# 用法：NAS=用户名@飞牛IP ops/deploy-nas.sh   （需要 SSH 免密登录，且该用户能免密 sudo）
set -euo pipefail
: "${NAS:?请设置 NAS=用户名@飞牛IP，例如 NAS=admin@192.168.1.10}"
cd "$(dirname "$0")/.."
# 数据库备份放在应用自己的数据目录（/var/apps/gamevault/var → 飞牛的 @appdata）下的 backups/
ssh -o BatchMode=yes "$NAS" 'V=/var/apps/gamevault/var; if [ -f $V/gamevault.db ]; then sudo -n mkdir -p $V/backups && sudo -n cp -a $V/gamevault.db $V/backups/gamevault.db.$(date +%Y%m%d%H%M); sudo -n sh -c "ls -1t $V/backups/gamevault.db.* | tail -n +21 | xargs -r rm -f"; fi; rm -rf /tmp/fnos-gamevault-build'
rsync -a --exclude .git --exclude web --exclude ops --exclude __pycache__ --exclude '*.fpk' ./ "$NAS":/tmp/fnos-gamevault-build/

if ssh -o BatchMode=yes "$NAS" 'test -d /var/apps/gamevault/target/server'; then
  ssh -o BatchMode=yes "$NAS" 'set -e; B=/tmp/fnos-gamevault-build; A=/var/apps/gamevault; C=/usr/local/bin/appcenter-cli
    # 程序文件归 root（和应用中心安装一致）；cmd/ 里有以 root 运行的脚本和特权助手，绝不能让别人可写
    sudo -n rsync -a --delete --chown=root:root --exclude __pycache__ --exclude app.sock $B/app/ $A/target/
    sudo -n rsync -a --delete --chown=root:root $B/cmd/ $A/cmd/
    sudo -n chmod -R go-w $A/cmd $A/target
    sudo -n rsync -a --delete $B/wizard/ $A/wizard/
    sudo -n cp $B/manifest $A/manifest
    sudo -n chmod 755 $A/cmd/*
    sudo -n $C stop gamevault >/dev/null 2>&1 || true
    sudo -n $C start gamevault >/dev/null 2>&1 || true
    sleep 5; sudo -n $C status gamevault; curl -s localhost:18868/api/health; echo; rm -rf $B'
else
  ssh -o BatchMode=yes "$NAS" 'umask 077; cat > /tmp/gv.pw' < "$HOME/.config/gamevault/admin-password"
  ssh -o BatchMode=yes "$NAS" 'set -e; cd /tmp/fnos-gamevault-build && /usr/local/bin/fnpack build --nosign >/dev/null; umask 077; printf "wizard_admin_password=%s\n" "$(cat /tmp/gv.pw)" > /tmp/gv.env; rm -f /tmp/gv.pw; sudo -n /usr/local/bin/appcenter-cli install-fpk gamevault.fpk -e /tmp/gv.env | tail -1; rm -f /tmp/gv.env; sleep 6; sudo -n /usr/local/bin/appcenter-cli status gamevault; curl -s localhost:18868/api/health; echo; rm -rf /tmp/fnos-gamevault-build'
fi

# 用同一份代码打一个安装包放到本机，给飞牛「应用中心 → 手动安装」升级用。
# 热部署不会更新应用中心的安装记录；拿以前打的旧包去升级，会把上面部署的修复整个覆盖回去。
VER=$(sed -n 's/^version *= *//p' manifest)
OUT="${GV_PKG_OUT:-$HOME/Downloads}/gamevault-$VER.fpk"
ssh -o BatchMode=yes "$NAS" 'rm -rf /tmp/gv-pkg'
rsync -a --exclude .git --exclude web --exclude ops --exclude docs --exclude design --exclude __pycache__ --exclude '*.fpk' ./ "$NAS":/tmp/gv-pkg/
# 打包机上导入了开发者证书（fnpack cert status）就打签名包，否则退回未签名包
KIND=$(ssh -o BatchMode=yes "$NAS" 'cd /tmp/gv-pkg && if /usr/local/bin/fnpack cert status 2>/dev/null | grep -q "is ready"; then /usr/local/bin/fnpack build >/dev/null && echo 签名; else /usr/local/bin/fnpack build --nosign >/dev/null && echo 未签名; fi')
scp -q "$NAS":/tmp/gv-pkg/gamevault.fpk "$OUT"
ssh -o BatchMode=yes "$NAS" 'rm -rf /tmp/gv-pkg'
echo "安装包（${KIND}，与刚部署的代码一致）：$OUT"
