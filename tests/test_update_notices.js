const assert = require('node:assert/strict');
const {isUnread, isOfficialNotice, isUpgraded} = require('../web/updates.js');
const notice = {id:'release:2026.10.21', version:'2026.10.21',
  url:'https://github.com/x107108/lianban-archive-desktop/releases/tag/v2026.10.21'};
assert.equal(isUnread(null,''),false);
assert.equal(isUnread(notice,''),true);
assert.equal(isUnread(notice,notice.id),false);
assert.equal(isUnread({...notice,id:'release:2026.10.22'},notice.id),true);
assert.equal(isOfficialNotice(notice),true);
for (const url of ['javascript:alert(1)','https://evil.example/download',notice.url+'/../../settings',notice.url+'?token=x']) {
  assert.equal(isOfficialNotice({...notice,url}),false);
}
assert.equal(isOfficialNotice({...notice,version:'../main'}),false);
assert.equal(isUpgraded('2026.12.12.10','2026.12.12.2','2026.12.12.10'),true);
assert.equal(isUpgraded('2026.12.13','2026.12.12.2','2026.12.12.10'),true);
assert.equal(isUpgraded('2026.12.12.3','2026.12.12.2','2026.12.12.10'),false);
assert.equal(isUpgraded('2026.12.12.0','2026.12.12','2026.12.12'),false);
assert.equal(isUpgraded(undefined,'2026.12.12','2026.12.13'),false);
console.log('Update notice unread state, official release identity and installed version checks passed.');
