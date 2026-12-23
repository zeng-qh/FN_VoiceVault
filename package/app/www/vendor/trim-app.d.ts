declare interface App {
    name: string;
    icon: string;
    headerIconVisible?: boolean;
    appName: string;
    serviceName?: string;
    alias?: string;
    type: AppType;
    componentUrl?: string;
    iframe?: boolean;
    microApp?: boolean;
    url?: string;
    description?: string;
    multiple?: boolean;
    hiddenDesktopIcon?: boolean;
    enableSettings?: boolean;
    enableMaximize?: boolean;
    width?: number;
    style?: any;
}

export declare interface AppAuthAuthorizeParams extends AppAuthBaseParams {
    path: string;
}

export declare interface AppAuthBaseParams {
    appName: string;
    redirectUri?: string;
    state?: string;
}

export declare type AppAuthCallbackError = 'access_denied';

export declare type AppAuthCallbackStatus = 'success' | 'cancel' | 'error';

export declare type AppAuthMethod = keyof typeof appAuthMethodRouteMap;

export declare interface AppAuthMethodParamsMap {
    pickFile: AppAuthPickFileParams;
    pickUserFile: AppAuthPickFileParams;
    pickSharedFile: AppAuthPickSharedFileParams;
    authorizeUserFile: AppAuthAuthorizeParams;
    authorizeSharedFile: AppAuthAuthorizeParams;
}

declare const appAuthMethodRouteMap: {
    readonly pickFile: "pick-file";
    readonly pickUserFile: "pick-user-file";
    readonly pickSharedFile: "pick-shared-file";
    readonly authorizeUserFile: "authorize-user-file";
    readonly authorizeSharedFile: "authorize-shared-file";
};

export declare type AppAuthParams<TMethod extends AppAuthMethod = AppAuthMethod> = AppAuthMethodParamsMap[TMethod];

export declare interface AppAuthPickFileParams extends AppAuthBaseParams {
    directory?: boolean;
    accept?: string[];
    sidebarGroup?: FilePickerParams['sidebarGroup'];
}

export declare interface AppAuthPickSharedFileParams extends AppAuthBaseParams {
    sidebarGroup?: FilePickerParams['sidebarGroup'];
}

export declare interface AppAuthResult {
    status?: AppAuthCallbackStatus;
    error?: AppAuthCallbackError;
    method?: AppAuthMethod;
    appName?: string;
    state?: string;
    path?: string[];
}

export declare type AppBridgeResponse<T> = {
    code: number;
    msg: string;
    data: T;
};

declare type AppBridgeResponse_2<T> = {
    code: number;
    msg: string;
    data: T;
};

declare enum AppType {
    INBUILT = "inbuilt",// 内置应用
    THIRD_PARTY = "third-party",// 第三方
    TEMPORARY = "temporary"
}

export declare type AuthorizeFileResult = boolean;

export declare interface FileDetailsOptions {
    admin?: boolean;
}

export declare interface FilePickerParams {
    /**
     * 是否多选
     *
     * @default false
     */
    multiple?: boolean;
    /**
     * 是否选择文件夹
     *
     * @default false
     */
    directory?: boolean;
    /**
     * 接受的文件扩展名，仅支持以 `.` 开头的后缀
     *
     * @example
     *   accept: ['.txt', '.jpg', '.png'];
     */
    accept?: string[];
    /**
     * 可选的范围 传入顺序决定侧边栏的顺序 myFiles. 我的文件 otherShare. 他人共享 external. 外接存储 favorites. 我的收藏 storage.
     * 存储空间（管理员）
     *
     * @default
     * ['myFiles']
     */
    sidebarGroup?: ('myFiles' | 'otherShare' | 'external' | 'remote' | 'favorites' | 'storage' | 'torrent' | 'team' | string)[];
    /**
     * 不可选的路径列表, 如果是路径也不可被展开
     *
     * @example
     *   disabledPaths: ['/vol1/1000/xxx', '/vol2/1000/yyy'];
     */
    disabledPaths?: string[];
    /**
     * 可选择的正则表达式(预留)
     *
     * @example
     *   selectablePatterns: [['\\.(torrent|bt)$', 'i']];
     */
    selectablePatterns?: [string, string][];
    /**
     * 扩充搜索 文件类型
     *
     * @example
     *   expandFiles: [
     *     {
     *       title: '我的种子',
     *       extension: '.torrent',
     *     },
     *   ];
     */
    expandFiles?: {
        /**
         * 侧边栏标题
         */
        title: string;
        /**
         * 文件扩展名
         */
        extension: string;
    }[];
    /**
     * 是否允许创建文件夹
     *
     * @default true
     */
    creatable?: boolean;
    /**
     * 标题
     *
     * @default '选择文件' ｜ '选择文件夹'
     */
    title?: string;
    /**
     * 确认按钮文本
     *
     * @default '确定'
     */
    okText?: string;
}

export declare interface FlutterInAppWebView {
    callHandler: (fn: string, ...params: Array<string | undefined>) => Promise<string>;
    _platformReady?: boolean;
}

/** Protocol support only; the host authorizes each request independently. */
export declare interface HostCapabilities {
    runtime: 'desktop' | 'web' | 'mobile' | 'unknown';
    sessionCredentials?: 1;
}

export declare interface HostSnapshot {
    status: string;
    host?: string;
    username?: string;
    currentSessionId?: string;
    sessions: Array<{
        id: string;
        label: string;
        host?: string;
        username?: string;
    }>;
    errorMessage?: string;
}

export declare type MobileObservableQueryResult<T> = ResponseData<T> & {
    reqId: string;
    result?: string;
};

declare type ObservableLike<T> = {
    subscribe: (observerOrNext?: ObservableObserver<T> | ((value: T) => void), error?: (error: unknown) => void, complete?: () => void) => ObservableSubscription;
};

declare type ObservableObserver<T> = {
    next?: (value: T) => void;
    error?: (error: unknown) => void;
    complete?: () => void;
};

declare type ObservableSubscription = {
    unsubscribe: () => void;
};

declare interface OpenAppParams {
    custom?: {
        name?: string;
    };
    app?: App;
    params?: {
        [key: string]: any;
    };
}

export declare interface PlatformConfig {
    theme: 'dark' | 'light';
    language: string;
    appVersion?: string;
    systemVersion: string;
    format: {
        date?: string;
        time?: string;
    };
}

export declare interface QueryConfig {
    timer?: boolean;
    observable?: boolean;
    encrypt?: boolean;
    timeout?: number;
    skipPreflight?: boolean;
    autoFailTips?: boolean;
    failTipsPrefix?: string;
}

export declare type ResponseData<T> = T extends undefined ? ResponseDataBase : ResponseDataBase & T;

declare interface ResponseDataBase {
    reqid: string;
    result: ResponseStatus;
    taskId?: string;
    type?: string;
    errmsg?: string;
    errno?: number;
    extra?: string;
}

declare enum ResponseStatus {
    SUCCESS = "succ",// 成功
    FAIL = "fail",// 失败
    CANCEL = "cancel",// 用户取消
    DOING = "doing"
}

export declare type SessionCredentialsResult = {
    code: 0;
    msg: string;
    data: {
        secret: string;
        token?: string;
    };
} | {
    code: 1;
    msg: string;
    error: 'NOT_SUPPORTED' | 'FORBIDDEN' | 'SESSION_UNAVAILABLE' | 'CONNECTION_CLOSED';
    data: null;
};

/**
 * Trim App 实例类
 */
declare class TrimApp {
    private options;
    private flutterInAppWebView;
    private osConnector;
    private initPromise;
    private reconnectPromise?;
    private appApiVersion?;
    private runtime?;
    private getRuntime;
    isWeb: boolean;
    isStandaloneWeb: boolean;
    constructor(options?: TrimAppOptions);
    private init;
    private getWebMethods;
    private loadAppMessage;
    private initMobileAppApi;
    private assertMobileAppApi;
    private isAtLeastVersion;
    private parseVersion;
    callAppMethod<T>(fn: string, ...params: Array<string | undefined>): Promise<T | null>;
    /**
     * 等待初始化完成
     *
     * @returns Promise
     */
    ready(): Promise<void>;
    /**
     * 初始化失败或未发现宿主后，重新探测 Web 宿主。
     * 已连接的宿主和移动端保持不变；业务请求需由调用方重新发起。
     */
    reconnectHost(): Promise<void>;
    /** Reads host protocol support, never an application's authorization status. */
    getHostCapabilities(): Promise<HostCapabilities>;
    /** Reads only this official application's Desktop session; never caches credentials. */
    getSessionCredentials(): Promise<SessionCredentialsResult>;
    /**
     * 获取配置
     */
    getOptions(): TrimAppOptions;
    /**
     * 更新配置
     */
    setOptions(options: Partial<TrimAppOptions>): void;
    /**
     * 获取平台配置
     */
    getPlatformConfig(): Promise<PlatformConfig>;
    getHostSnapshot(): Promise<HostSnapshot>;
    getAppAuthBaseUrl(): Promise<string>;
    buildAppAuthUrl<TMethod extends AppAuthMethod>(method: TMethod, params: AppAuthParams<NoInfer<TMethod>>): Promise<string>;
    openAppAuth<TMethod extends AppAuthMethod>(method: TMethod, params: AppAuthParams<NoInfer<TMethod>>, options?: {
        target?: string;
        features?: string;
    }): Promise<string>;
    parseAppAuthCallback(input?: string | URL | URLSearchParams): AppAuthResult;
    openApp(anchor: string): Promise<unknown>;
    /**
     * setTitle - 设置标题
     *
     * @param title 标题文本
     */
    setTitle(title: string): Promise<void | undefined>;
    /**
     * setExitPageTips - 设置退出页面提示
     *
     * @param params 提示参数
     */
    setExitPageTips(params?: {
        title?: string;
        content?: string;
    }): Promise<unknown>;
    /**
     * 通过应用打开某个文件
     */
    openFile(path: string): Promise<unknown>;
    /**
     * 打开文件管理器
     */
    openFileManager(path: string): Promise<unknown>;
    showFileDetails(paths: string[], options?: FileDetailsOptions): Promise<unknown>;
    authorizeUserFile(path: string): Promise<AppBridgeResponse_2<AuthorizeFileResult> | undefined>;
    authorizeSharedFile(path: string): Promise<AppBridgeResponse_2<AuthorizeFileResult> | undefined>;
    /**
     * 打开当前应用在系统中的应用设置页
     */
    openAppSetting(): Promise<unknown>;
    /**
     * 打开自定义应用
     *
     * @param appName 自定义应用标识
     * @param options 自定义应用配置和打开参数
     */
    openCustomApp(appName: string, options: OpenAppParams): Promise<void>;
    /**
     * 打开外部链接 App 端通过系统浏览器打开，Web 端沿用 window.open 行为
     */
    openURL(url: string, target?: string, features?: string): Promise<unknown>;
    /**
     * 关闭应用
     */
    close(): Promise<unknown>;
    /**
     * 请求接口
     */
    query<T>(params: any, config: QueryConfig & {
        observable: true;
    }): Promise<ObservableLike<ResponseData<T>>>;
    query<T>(params: any, config?: QueryConfig): Promise<ResponseData<T>>;
    refreshToken(): Promise<void>;
    /**
     * 监听事件（仅 Web 平台）
     */
    $on(event: string, cb: (...args: any[]) => void): Promise<void>;
    /**
     * 取消监听事件（仅 Web 平台）
     */
    $off(event: string, cb: (...args: any[]) => void): Promise<void>;
    /**
     * 监听一次事件（仅 Web 平台）
     */
    $once(event: string, cb: (...args: any[]) => void): Promise<void>;
    /**
     * 选择文件
     */
    pickFile(params: FilePickerParams): Promise<string[] | undefined>;
    /**
     * 选择用户文件并授权给当前应用
     */
    pickUserFile(params?: FilePickerParams): Promise<AppBridgeResponse_2<string[]> | undefined>;
    /**
     * 选择共享文件并授权给当前应用
     */
    pickSharedFile(params?: Omit<FilePickerParams, 'directory'>): Promise<AppBridgeResponse_2<string[]> | undefined>;
}
export { TrimApp }
export default TrimApp;

/**
 * SDK 配置选项
 */
export declare interface TrimAppOptions {
    /** Installed NAS application ID used by extension-host file authorization. */
    appName?: string;
    /**
     * 是否开启 debug 模式，开启后会输出日志
     */
    debug?: boolean;
}

export { }


declare global {
    interface Window {
        flutter_inappwebview: FlutterInAppWebView;
        fnAppMessage?: (message: string) => void;
        _flutter_onAppObservableQueryResult?: (message: string | MobileObservableQueryResult<any>) => void;
        onAppHeaderGoBack?: () => boolean | number | string;
    }
}
