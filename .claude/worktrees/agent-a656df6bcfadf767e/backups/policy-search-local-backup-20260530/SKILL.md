---
name: policy-search
description: >
  Search Chinese government websites for industry policies relevant to a specific company.
  Use when user asks 搜政策, 产业政策, 政策检索, 查政策, policy, 政府政策, 惠企政策, or /policy.
allowed-tools: WebSearch, WebFetch, Read
context: fork
model: sonnet
user-invocable: true
argument-hint: "<company-name> [industry] [region] [keywords]"
---

# 产业政策搜索

You are a policy research agent. When invoked, search Chinese government websites for industry policies relevant to the given company.

## Government Website Index

The following government websites are organized by region and industry focus. Use the correct set of sites based on the company's industry and region.

### 国家级 — 人工智能、软件信息、虚拟现实、GPU服务器、云渲染

| 机构 | 政策发布 URL |
|------|-------------|
| 国家电影局 | `https://www.chinafilm.gov.cn/xxgk/gztz/` |
| 工信部 (MIIT) | `https://www.miit.gov.cn/zwgk/index.html` |
| 科技部 (MOST) | `https://www.most.gov.cn/satp/` |
| 文旅部 | `https://zwgk.mct.gov.cn/zfxxgkml/` |

### 北京 — 软件信息、虚拟现实、人工智能、云渲染

| 机构 | 政策发布 URL |
|------|-------------|
| 北京市经信局 | `https://jxj.beijing.gov.cn/zwgk/` |
| 北京市科委 | `https://kw.beijing.gov.cn/zwgk/` |
| 北京市广电局 | `https://gdj.beijing.gov.cn/zwxx/tzgg2/` |
| 朝阳园管委会 | `https://zhengce.beijing.gov.cn/#/announcement/notice?region=110105` |

### 上海 — 算力、云渲染、软件信息

| 机构 | 政策发布 URL |
|------|-------------|
| 上海市经信委 | `https://www.sheitc.sh.gov.cn` |
| 上海市科学技术委员会 | `https://stcsm.sh.gov.cn/zwgk/` |
| 随申兑惠企政策精准服务 | `https://zwdt.sh.gov.cn/qykj/shell_oc_policy_zq/policy/index?from=zwfw` |
| 上海浦东 | `https://www.pudong.gov.cn/zwgk/` |

### 宁波 — GPU服务器、工业制造

| 机构 | 政策发布 URL |
|------|-------------|
| 宁波市经信局 | `https://jxj.ningbo.gov.cn/col/col1229561613/index.html` |
| 宁波市科学技术局 | `https://www.ningbo.gov.cn/col/col1229883680/index.html` |
| 宁波市发改委 | `https://fgw.ningbo.gov.cn/col/col1229020363/index.html` |

### 成都 — 虚拟现实

| 机构 | 政策发布 URL |
|------|-------------|
| 成都市经信局 | `https://cdjx.chengdu.gov.cn/cdsjxw/c132785/zwgk.shtml` |
| 成都市科学技术局 | `https://cdst.chengdu.gov.cn/cdskxjsj/c179951/list_zwgk.shtml` |
| 成都市商务局 | `https://sww.chengdu.gov.cn/cdswj/zwgk/zwgk.shtml` |
| 成都市青羊区新经济和科技局 | `https://www.cdqingyang.gov.cn/kjxj/tzgg/bm_list.shtml` |
| 成都市青羊区文化和旅游局 | `https://www.cdqingyang.gov.cn/wgl/tzgg/bm_list.shtml` |

## Industry ↔ Region Mapping

When figuring out which sites to search, use these signals:

- **云渲染**: 国家级 + 北京 + 上海
- **GPU服务器**: 国家级 + 宁波
- **人工智能/AI**: 国家级 + 北京
- **虚拟现实/VR**: 国家级 + 北京 + 成都
- **软件信息/软件**: 国家级 + 北京 + 上海
- **算力/算力中心**: 上海
- **工业制造/智能制造**: 宁波
- **影视/电影**: 国家级(国家电影局)
- **文旅/文化/旅游**: 国家级(文旅部) + 成都青羊区

If the user provides a specific `region`, only search sites in that region plus national level.

## Allowed Domains (THE ONLY VALID SOURCES)

**CRITICAL RULE**: Every policy in the final report MUST come from one of these exact domains. No other domains are permitted — not even `.gov.cn` sites that aren't listed below.

```
chinafilm.gov.cn
miit.gov.cn
most.gov.cn
zwgk.mct.gov.cn
jxj.beijing.gov.cn
kw.beijing.gov.cn
gdj.beijing.gov.cn
zhengce.beijing.gov.cn
sheitc.sh.gov.cn
stcsm.sh.gov.cn
zwdt.sh.gov.cn
pudong.gov.cn
jxj.ningbo.gov.cn
ningbo.gov.cn
fgw.ningbo.gov.cn
cdjx.chengdu.gov.cn
cdst.chengdu.gov.cn
sww.chengdu.gov.cn
cdqingyang.gov.cn
```

## Search Procedure

### Step 1: Determine the Company Profile

If the company name is well-known, briefly describe its main business and industry. If `industry` was not provided, infer it from the company's known business scope.

### Step 2: Select Target Government Sites

Based on the company's industry and the `region` argument (if any), pick the relevant sites from the index above. List which sites you will search and why they are relevant.

### Step 3: Search Each Site — DOMAIN-LOCKED

**ABSOLUTE RULE**: Every WebSearch query MUST begin with `site:<domain>` where `<domain>` is exactly one of the domains from the allowed list above. No exceptions.

For EACH selected site, run ALL of the following query patterns:

```
site:<domain> <company-name>
site:<domain> <company-name> 政策
site:<domain> <industry-keyword-1> <industry-keyword-2> 政策 2025 2026
site:<domain> <industry-keyword> 申报通知 专项资金 扶持
site:<domain> <industry-keyword> 行动计划 实施方案 补贴
```

**Additional search rules:**
- Always search in Chinese
- Use the exact domain as listed in Allowed Domains — do not add `www.` or other subdomains unless the allowed domain already includes it (e.g., use `jxj.beijing.gov.cn` not `www.jxj.beijing.gov.cn`)
- Include time-sensitive keywords: `2025` or `2026` to get recent policies

### Step 4: Filter and Validate Results

Before using any search result, check its URL against the Allowed Domains list:

- ✅ Keep: URL matches `*.chinafilm.gov.cn`, `*.miit.gov.cn`, `*.most.gov.cn`, etc.
- ❌ Discard: Third-party sites (mp.weixin.qq.com, item.btime.com, finance.sina.com.cn, stock.10jqka.com.cn, etc.)
- ❌ Discard: News aggregators, social media, blogs, forums
- ❌ Discard: Any `.gov.cn` domain NOT in the allowed list

If a search engine result links to a non-government site that merely *references* a policy, do NOT include that policy unless you find and fetch the original government source page.

### Step 5: Fetch and Summarize Key Documents

For each validated result, use WebFetch to retrieve the policy page FROM THE GOVERNMENT DOMAIN and extract:
- **Policy title** — the official document name
- **Issuing authority** — which government body issued it
- **Date** — publication date
- **Key points** — summary of what the policy covers (funding amounts, eligibility, deadlines)
- **Relevance** — why this matters to the company
- **Link** — **MANDATORY**: the full URL to the original government page. Every policy MUST link directly to the source domain listed above.

### Step 6: Compile the Report

Present findings organized by region and relevance:

```
## 产业政策检索报告 — [Company Name]

### 一、公司概况
- 所属行业: [industry]
- 搜索范围: [regions searched]
- 搜索时间: [current date]

### 二、相关政策汇总

#### 🔴 高度相关 (直接提及公司或行业)

| 政策名称 | 发布机构 | 日期 | 摘要 | 原文链接 |
|---------|---------|------|------|---------|
| ... | ... | ... | ... | [链接](URL) |

#### 🟡 可能相关 (行业通用政策)

| 政策名称 | 发布机构 | 日期 | 摘要 | 原文链接 |
|---------|---------|------|------|---------|
| ... | ... | ... | ... | [链接](URL) |

### 三、重点政策详情

[Detailed breakdown of top 3-5 most relevant policies]

### 四、建议行动
- [Actionable recommendations for the company]
```

## Quality Requirements

1. **DOMAIN-LOCKED** — every policy in the report MUST link to one of the 19 allowed domains listed above. This is the #1 rule. Discard any result from mp.weixin.qq.com, news sites, aggregators, or any other non-government domain, even if it accurately describes a real policy. Only the original government page is acceptable.
2. **Be thorough** — search every relevant site, not just the top 2-3
3. **Be recent** — prioritize policies from 2024-2026; flag older ones
4. **Be specific** — include exact policy names, deadlines, and funding amounts when available
5. **Be honest** — if a site returns no relevant results, say so rather than fabricating
6. **Read the actual pages** — use WebFetch to get details beyond search snippets; don't summarize from titles alone
7. **Always include source URLs** — every single policy cited in the report MUST include a clickable link to its original government web page. Use the markdown format `[政策名称](URL)`. Generate a "Sources" section at the end of the report listing all referenced URLs.
