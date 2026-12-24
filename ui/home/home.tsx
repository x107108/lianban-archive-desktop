import { renderToStaticMarkup } from "react-dom/server";
import { Button } from "@/components/base/buttons/button";
import { IconButton } from "@/components/base/buttons/icon-button";
import { Chip } from "@/components/base/badges/chip";
import { Skeleton } from "@/components/base/skeleton/skeleton";
import { StatCards, type Stat } from "@/components/application/dashboard/stat-cards";
import { ScrollFade, SCROLL_FADE_DISTANCE } from "@/components/foundations/scroll-fade/scroll-fade";
import { cx } from "@/utils/cx";
import { DirectionProvider } from "@/components/foundations/direction/direction";
import {
  RiArrowRightLine, RiBarChartBoxLine, RiStackLine, RiFireLine, RiFlagLine, RiFileCopyLine, RiDownload2Line,
  RiSearchLine, RiLineChartLine, RiForbid2Line, RiPriceTag3Line, RiSettings3Line, RiStickyNoteLine, RiCloseLine, RiEditLine, RiMapPinLine, RiFolderOpenLine, RiArrowRightSLine, RiArrowLeftSLine, RiAddLine, RiMegaphoneLine,
} from "@remixicon/react";

const stats: Stat[] = [
  { icon: RiBarChartBoxLine, label: "涨停家数", value: <span data-stat="total">—</span>, caption: "当前筛选结果", delta: "", deltaColor: "neutral" },
  { icon: RiFireLine, label: "最高连板", value: <><span data-stat="max_boards">—</span><span className="ms-2 text-body-medium text-text-tertiary">板</span></>, caption: <span id="date-height-note">当前筛选最高高度</span>, delta: "", deltaColor: "neutral" },
  { icon: RiFlagLine, label: "首板家数", value: <span data-stat="first_boards">—</span>, caption: "当前筛选中的首板", delta: "", deltaColor: "neutral" },
  { icon: RiBarChartBoxLine, label: "跌停家数", value: <span id="date-limit-down-count" data-stat="limit_down">—</span>, caption: <span id="date-limit-down-caption">当前筛选结果</span>, delta: "", deltaColor: "neutral" },
];

const navItems = [
  { id: "nav-search", label: "历史检索", text: "检索", icon: RiSearchLine },
  { id: "nav-intraday", label: "股票分时", text: "分时", icon: RiLineChartLine },
  { id: "nav-blacklist", label: "黑名单", text: "黑名单", icon: RiForbid2Line, disabled: true },
  { id: "nav-tags", label: "标签管理", text: "标签管理", icon: RiPriceTag3Line, disabled: true },
  { id: "nav-settings", label: "设置", text: "设置", icon: RiSettings3Line, hidden: true, controls: "settings-view" },
];

const stockStats: Stat[] = [
  { icon: RiBarChartBoxLine, label: "累计涨停天数", value: <span data-stat="limit_days">—</span>, caption: "全部已收录涨停记录", delta: "", deltaColor: "neutral" },
  { icon: RiFireLine, label: "最高连板", value: <><span data-stat="max_boards">—</span><span className="ms-2 text-body-medium text-text-tertiary">板</span></>, caption: "已收录历史最高高度", delta: "", deltaColor: "neutral" },
  { icon: RiStackLine, label: "涨停周期", value: <span data-stat="cycles">—</span>, caption: "含首板独立周期", delta: "", deltaColor: "neutral" },
];

const dateArrows = [
  { prefix: "", labels: ["上一个有数据的交易日", "下一个有数据的交易日"] },
  { prefix: "minute-", labels: ["上一个交易日", "下一个交易日"] },
];

const closeButtons = [
  { id: "close-announcement", label: "关闭公告" },
  { id: "close-cycle-day", label: "关闭当天梯队数据", autoFocus: true },
  { id: "close-shareholder-info", label: "关闭共同股东说明" },
  { id: "close-tags", label: "关闭股票资料", autoFocus: true },
  { id: "tag-merge-close", label: "关闭标签合并提示" },
  { id: "tag-delete-close", label: "关闭标签删除提示" },
  { id: "tag-node-close", label: "关闭新建标签" },
  { id: "tag-batch-close", label: "关闭添加股票" },
];

export function renderHomeParts() {
  return {
    stats: renderToStaticMarkup(<div id="date-stats" className="boardui-stats unified-date-stats" aria-label="当日统计"><DirectionProvider locale="zh-CN"><StatCards stats={stats} className="home-stat-cards" /></DirectionProvider></div>),
    stockStats: renderToStaticMarkup(<div id="stock-stats" className="boardui-stats stock-stats" aria-label="个股统计"><DirectionProvider locale="zh-CN"><StatCards stats={stockStats} className="home-stat-cards stock-stat-cards" /></DirectionProvider></div>),
    queryHeading: renderToStaticMarkup(<div className="query-panel-heading"><h2>档案检索</h2><p>选择交易日，或搜索一只股票回看历史</p></div>),
    stockEditorHeadings: [
      { id: "stock-editor-address-title", html: renderToStaticMarkup(<h3 id="stock-editor-address-title"><span className="stock-editor-section-icon"><RiMapPinLine aria-hidden="true" /></span>地址</h3>) },
      { id: "stock-editor-tags-title", html: renderToStaticMarkup(<h3 id="stock-editor-tags-title"><span className="stock-editor-section-icon"><RiPriceTag3Line aria-hidden="true" /></span>标签</h3>) },
      { id: "stock-note-title", html: renderToStaticMarkup(<h3 id="stock-note-title"><span className="stock-editor-section-icon"><RiStickyNoteLine aria-hidden="true" /></span>备注</h3>) },
    ],
    loading: renderToStaticMarkup(<div className="loading-state motion-safe:animate-pulse"><span className="sr-only">正在加载</span><Skeleton shape="text" className="h-5 w-full" /><Skeleton shape="text" className="h-5 w-4/5" /><Skeleton shape="text" className="h-5 w-3/5" /></div>),
    scrollFades: ["stock-note-reader-body", "stock-editor-body", "minute-stock-list", "minute-sector-list", "tag-manager-members", "tag-batch-preview", "cycle-day-results"].map(id => ({
      id,
      html: renderToStaticMarkup(<ScrollFade progress={0} surfaceClassName={id === "stock-editor-body" ? "from-background-secondary-default" : "from-background-primary-default"} />),
    })),
    scrollFadeDistance: SCROLL_FADE_DISTANCE,
    dateStatusChips: ["date", "historical-similarity", "historical-sector-similarity", "morning-leaders", "afternoon-leaders", "micro-leaders"].map(scope => {
      const id = `${scope}-provisional`;
      return { id, html: renderToStaticMarkup(<Chip id={id} color="soft" variant="caption" className="py-0.5" hidden>盘中暂定</Chip>) };
    }),
    stockCardEditButton: renderToStaticMarkup(
      <IconButton icon={RiEditLine} size="small" className="stock-card-edit size-6 rounded-full border-solid shadow-xs"
        aria-label="编辑标签和备注" aria-haspopup="dialog" />
    ),
    buttons: [
      { id: "stock-query-button", html: renderToStaticMarkup(<Button id="stock-query-button" type="submit" className="button primary query-control-button query-action" trailingIcon={RiArrowRightLine}>查询</Button>) },
      { id: "latest-date", html: renderToStaticMarkup(<Button id="latest-date" className="button secondary query-control-button query-latest-date" variant="secondary">最新交易日</Button>) },
      { id: "minute-latest-date", html: renderToStaticMarkup(<Button id="minute-latest-date" className="button secondary query-control-button query-latest-date" variant="secondary" title="项目交易日历中的最新交易日，未缓存分时按需读取" disabled>最新交易日</Button>) },
      { id: "minute-refresh", html: renderToStaticMarkup(<Button id="minute-refresh" className="button secondary query-control-button query-action" variant="secondary">刷新数据</Button>) },
      { id: "minute-compare-clear", html: renderToStaticMarkup(<Button id="minute-compare-clear" className="button secondary query-control-button" variant="secondary" aria-label="清空股票选择" disabled>清空</Button>) },
      { id: "minute-sector-clear", html: renderToStaticMarkup(<Button id="minute-sector-clear" className="button secondary query-control-button" variant="secondary" aria-label="清空板块选择" disabled>清空</Button>) },
      { id: "announcement-button", html: renderToStaticMarkup(<Button id="announcement-button" variant="ghost" size="small" trailingIcon={RiMegaphoneLine} aria-haspopup="dialog" aria-controls="announcement-dialog">公告</Button>) },
      { id: "confirm-announcement", html: renderToStaticMarkup(<Button id="confirm-announcement" className="button primary">知道了</Button>) },
      { id: "close-stock-note-reader", html: renderToStaticMarkup(<IconButton id="close-stock-note-reader" className="icon-button" type="submit" icon={RiCloseLine} aria-label="关闭股票备注" autoFocus />) },
      { id: "close-industry-ebk", html: renderToStaticMarkup(<IconButton id="close-industry-ebk" className="icon-button" type="submit" icon={RiCloseLine} aria-label="关闭导出弹窗" />) },
      { id: "industry-ebk-copy", html: renderToStaticMarkup(<Button id="industry-ebk-copy" variant="secondary" size="small" leadingIcon={RiFileCopyLine}>复制地址</Button>) },
      { id: "industry-ebk-all", html: renderToStaticMarkup(
          <Button id="industry-ebk-all" variant="secondary" className="industry-ebk-option" leadingIcon={RiFolderOpenLine} trailingIcon={RiDownload2Line}
            aria-labelledby="industry-ebk-all-label" aria-describedby="industry-ebk-all-detail">
            <span id="industry-ebk-all-label" className="industry-ebk-label">导出所有板块</span>
            <span id="industry-ebk-all-detail" className="industry-ebk-detail" />
          </Button>
        ) },
      { id: "minute-search-clear", html: renderToStaticMarkup(
        <IconButton id="minute-search-clear" icon={RiCloseLine} className="absolute end-0 top-0 border-0 bg-transparent shadow-none"
          aria-label="清除股票搜索" title="清除股票搜索" aria-controls="minute-compare-search" />
      ) },
      { id: "blacklist-add-button", html: renderToStaticMarkup(<Button id="blacklist-add-button" type="submit" className="button primary" leadingIcon={RiAddLine}>加入黑名单</Button>) },
      { id: "blacklist-refresh", html: renderToStaticMarkup(<Button id="blacklist-refresh" className="button secondary small" variant="secondary" size="small">刷新列表</Button>) },
      { id: "tag-manager-create", html: renderToStaticMarkup(<Button id="tag-manager-create" className="button primary small" size="small" leadingIcon={RiAddLine}>新建父级</Button>) },
      { id: "tag-manager-refresh", html: renderToStaticMarkup(<Button id="tag-manager-refresh" className="button secondary small" variant="secondary" size="small">刷新列表</Button>) },
      { id: "tag-manager-add-button", html: renderToStaticMarkup(<Button id="tag-manager-add-button" type="submit" className="button primary small" size="small">加入标签</Button>) },
      { id: "tag-delete-confirm", html: renderToStaticMarkup(<Button id="tag-delete-confirm" variant="danger">确认删除</Button>) },
      { id: "add-tag", html: renderToStaticMarkup(<Button id="add-tag" className="button secondary stock-editor-add" variant="secondary" disabled>添加</Button>) },
      { id: "save-stock-note", html: renderToStaticMarkup(<Button id="save-stock-note" type="submit" className="button secondary stock-editor-add" variant="secondary" disabled>添加</Button>) },
      { id: "cancel-tags", html: renderToStaticMarkup(<Button id="cancel-tags" className="button secondary" variant="secondary">关闭</Button>) },
      { id: "save-tags", html: renderToStaticMarkup(<Button id="save-tags" type="submit" form="tag-editor-form" className="button primary">保存</Button>) },
      ...[["storage", "选择本地数据文件夹"], ["ebk", "选择 EBK 导出文件夹"]].map(([key, label]) => ({
        id: key + "-directory", html: renderToStaticMarkup(<Button id={key + "-directory"} variant="secondary" className="button secondary storage-directory" leadingIcon={RiFolderOpenLine} trailingIcon={RiArrowRightSLine} aria-label={label} aria-describedby={key + "-path " + key + "-help"} disabled><span className="storage-directory-content"><span className="storage-directory-details"><span className="storage-directory-caption">当前文件夹</span><bdi id={key + "-path"} /></span><span className="storage-directory-action">选择文件夹</span></span></Button>),
      })),
      ...dateArrows.flatMap(({ prefix, labels }) => ["prev", "next"].map((direction, index) => {
        const id = `${prefix}${direction}-date`;
        return { id, html: renderToStaticMarkup(<IconButton id={id} className="icon-button" icon={index === 0 ? RiArrowLeftSLine : RiArrowRightSLine} aria-label={labels[index]} disabled />) };
      })),
      ...closeButtons.map(({ id, label, autoFocus }) => ({ id, html: renderToStaticMarkup(<IconButton id={id} className="icon-button" icon={RiCloseLine} aria-label={label} autoFocus={autoFocus} />) })),
      ...navItems.map(item => ({id:item.id, html:renderToStaticMarkup(<Button id={item.id} variant="ghost" leadingIcon={item.icon} aria-label={item.label} aria-current={item.id === "nav-search" ? "page" : undefined} aria-controls={item.controls} disabled={item.disabled} hidden={item.hidden} className={cx("nav-item", item.id === "nav-search" && "active")}>{item.text}</Button>)})),
    ],
  };
}
