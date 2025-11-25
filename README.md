
> 注：当前项目为 Serverless Devs 应用，由于应用中会存在需要初始化才可运行的变量（例如应用部署地区、函数名等等），所以**不推荐**直接 Clone 本仓库到本地进行部署或直接复制 s.yaml 使用，**强烈推荐**通过 `s init ${模版名称}` 的方法或应用中心进行初始化，详情可参考[部署 & 体验](#部署--体验) 。

#  帮助文档
<p align="center" class="flex justify-center">
    <a href="https://www.serverless-devs.com" class="ml-1">
    <img src="http://editor.devsapp.cn/icon?package=agentrun-integration-template&type=packageType">
  </a>
  <a href="http://www.devsapp.cn/details.html?name=agentrun-integration-template" class="ml-1">
    <img src="http://editor.devsapp.cn/icon?package=agentrun-integration-template&type=packageVersion">
  </a>
  <a href="http://www.devsapp.cn/details.html?name=agentrun-integration-template" class="ml-1">
    <img src="http://editor.devsapp.cn/icon?package=agentrun-integration-template&type=packageDownload">
  </a>
</p>

<description>

AgentRun 运行时集成模版，作为中间层代理真实的 AgentRun 运行时服务，提供秘钥的保存、独立访问 Web 以及 API 访问能力。

</description>

<codeUrl>

- [:smiley_cat: 代码](https://github.com/devsapp/agentrun-template)

</codeUrl>
<preview>



</preview>


## 前期准备

使用该项目，您需要有开通以下服务并拥有对应权限：

<service>
</service>

<remark>

您还需要注意：
1. 项目依赖阿里云函数计算服务，会产生相应资费，请关注您的资源包使用情况和费用
2. 部署前需要准备好 AgentRun 运行时服务的地址
3. 首次访问可能需要等待函数冷启动，请耐心等待

</remark>

<disclaimers>

免责声明：

1. 该项目的应用模板完全开源，由社区开发者贡献，阿里云仅提供了算力支持；
2. 使用本模版前请确保您已了解 AgentRun 相关服务的使用规范；

</disclaimers>

## 部署 & 体验

<appcenter>
   
- :fire: 通过 [Serverless 应用中心](https://fcnext.console.aliyun.com/applications/create?template=agentrun-integration-template) ，
  [![Deploy with Severless Devs](https://img.alicdn.com/imgextra/i1/O1CN01w5RFbX1v45s8TIXPz_!!6000000006118-55-tps-95-28.svg)](https://fcnext.console.aliyun.com/applications/create?template=agentrun-integration-template) 该应用。
   
</appcenter>
<deploy>
    
- 通过 [Serverless Devs Cli](https://www.serverless-devs.com/serverless-devs/install) 进行部署：
  - [安装 Serverless Devs Cli 开发者工具](https://www.serverless-devs.com/serverless-devs/install) ，并进行[授权信息配置](https://docs.serverless-devs.com/fc/config) ；
  - 初始化项目：`s init agentrun-integration-template -d agentrun-integration-template`
  - 进入项目，并进行项目部署：`cd agentrun-integration-template && s deploy -y`
   
</deploy>

## 案例介绍

<appdetail id="flushContent">

### 简介

本项目是 AgentRun 运行时的集成模版，通过函数计算提供了一个中间层服务，用于代理访问真实的 AgentRun 运行时服务。

### 背景

在使用 AgentRun 智能体服务时，开发者通常需要：
1. 安全地管理和存储 API 秘钥
2. 提供独立的 Web 访问界面
3. 支持 API 接口调用

本模版将这些能力集成到一个 Serverless 应用中，让开发者可以快速部署和使用。

### 价值

- **安全性**：在服务端安全存储和管理 API 秘钥，避免前端暴露
- **便捷性**：一键部署，即刻拥有独立的 AgentRun 服务实例
- **灵活性**：同时支持 Web 界面访问和 API 调用，满足不同使用场景
- **低成本**：基于函数计算按量付费，无需维护服务器


</appdetail>

## 使用流程

<usedetail id="flushContent">




</usedetail>

## 注意事项

<matters id="flushContent">

部署时需要提供以下参数：
- **AgentRuntimeId**：智能体运行时 ID
- **AgentName**：智能体名称
- **AgentRuntime函数名**：部署的函数名称
- **智能体服务地址**：真实的 AgentRun 运行时服务地址

</matters>


<devgroup>


## 开发者社区

您如果有关于错误的反馈或者未来的期待，您可以在 [Serverless Devs repo Issues](https://github.com/serverless-devs/serverless-devs/issues) 中进行反馈和交流。如果您想要加入我们的讨论组或者了解 FC 组件的最新动态，您可以通过以下渠道进行：

<p align="center">  

| <img src="https://serverless-article-picture.oss-cn-hangzhou.aliyuncs.com/1635407298906_20211028074819117230.png" width="130px" > | <img src="https://serverless-article-picture.oss-cn-hangzhou.aliyuncs.com/1635407044136_20211028074404326599.png" width="130px" > | <img src="https://serverless-article-picture.oss-cn-hangzhou.aliyuncs.com/1635407252200_20211028074732517533.png" width="130px" > |
| --------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| <center>微信公众号：`serverless`</center>                                                                                         | <center>微信小助手：`xiaojiangwh`</center>                                                                                        | <center>钉钉交流群：`33947367`</center>                                                                                           |
</p>
</devgroup>
