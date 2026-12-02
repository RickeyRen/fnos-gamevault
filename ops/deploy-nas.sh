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
    sudo -n rsync -a --delete --exclude __pycache__ $B/app/ $A/target/
    sudo -n rsync -a --delete $B/cmd/ $A/cmd/
    sudo -n rsync -a --delete $B/wizard/ $A/wizard/
    sudo -n cp $B/manifest $A/manifest
    sudo -n chmod +x $A/cmd/* $A/target/server/main.py
    sudo -n $C stop gamevault >/dev/null 2>&1 || true
    sudo -n $C start gamevault >/dev/null 2>&1 || true
    sleep 5; sudo -n $C status gamevault; curl -s localhost:18868/api/health; echo; rm -rf $B'
else
  ssh -o BatchMode=yes "$NAS" 'umask 077; cat > /tmp/gv.pw' < "$HOME/.config/gamevault/admin-password"
  ssh -o BatchMode=yes "$NAS" 'set -e; cd /tmp/fnos-gamevault-build && /usr/local/bin/fnpack build --nosign >/dev/null; umask 077; printf "wizard_admin_password=%s\n" "$(cat /tmp/gv.pw)" > /tmp/gv.env; rm -f /tmp/gv.pw; sudo -n /usr/local/bin/appcenter-cli install-fpk gamevault.fpk -e /tmp/gv.env | tail -1; rm -f /tmp/gv.env; sleep 6; sudo -n /usr/local/bin/appcenter-cli status gamevault; curl -s localhost:18868/api/health; echo; rm -rf /tmp/fnos-gamevault-build'
fi
