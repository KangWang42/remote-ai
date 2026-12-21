using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace RemoteCli {
/// Resolves Codex's active model catalog when Codex uses a custom API provider or local config overrides,
/// and computes lightweight fingerprints of tool configuration files so cached model lists refresh immediately.
public sealed class CodexModels {
    public sealed class ProviderEndpoint {
        public Uri BaseUrl;
        public string BearerKey = "";
        public Dictionary<string, string> Headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    }

    static readonly Regex CatalogJsonLine = new Regex(@"^\s*model_catalog_json\s*=\s*(?:""([^""\\]*(?:\\.[^""\\]*)*)""|'([^']*)')", RegexOptions.Multiline);

    /// Lightweight fingerprint of Codex's config/catalog files and non-secret routing env vars.
    public static string ConfigFingerprint(string codexHome, Func<string, string> envLookup = null) {
        Func<string, string> env = envLookup ?? Environment.GetEnvironmentVariable;
        var parts = new List<string>();
        string home = codexHome ?? "";
        parts.Add("h=" + home);
        parts.Add("u=" + (env("OPENAI_BASE_URL") ?? ""));
        parts.Add("m=" + (env("CODEX_MODEL") ?? ""));
        if (home.Length > 0) {
            string configPath = Path.Combine(home, "config.toml");
            parts.Add("c=" + FileStamp(configPath));
            parts.Add("a=" + FileStamp(Path.Combine(home, "auth.json")));
            parts.Add("mc=" + FileStamp(Path.Combine(home, "models_cache.json")));
            string catalogPath = CatalogPathFromConfig(configPath, home);
            if (catalogPath.Length > 0) parts.Add("cj=" + catalogPath + ":" + FileStamp(catalogPath));
        }
        return String.Join("|", parts);
    }

    /// Lightweight fingerprint of Claude Code's settings files and non-secret routing env vars.
    public static string ClaudeConfigFingerprint(string claudeHome, Func<string, string> envLookup = null) {
        Func<string, string> env = envLookup ?? Environment.GetEnvironmentVariable;
        var parts = new List<string>();
        string home = claudeHome ?? "";
        parts.Add("h=" + home);
        parts.Add("u=" + (env("ANTHROPIC_BASE_URL") ?? ""));
        parts.Add("m=" + (env("ANTHROPIC_MODEL") ?? ""));
        if (home.Length > 0) {
            parts.Add("s=" + FileStamp(Path.Combine(home, "settings.json")));
            parts.Add("sl=" + FileStamp(Path.Combine(home, "settings.local.json")));
        }
        return String.Join("|", parts);
    }

    /// Reconciles Codex's `model/list` with `config/read` and, for custom API providers without a Codex catalog
    /// override, queries `<base_url>/models` so renamed or third-party API models appear in the picker.
    public static Models.Choice[] Resolve(
        IEnumerable<Models.Choice> listed,
        Dictionary<string, object> config,
        Func<ProviderEndpoint, Models.Choice[]> fetchProviderModels = null,
        Func<string, string> envLookup = null,
        string codexHome = null) {

        Func<string, string> env = envLookup ?? Environment.GetEnvironmentVariable;
        var baseList = (listed ?? new Models.Choice[0]).Where(c => c != null).Select(Clone).ToList();
        if (config == null) return baseList.ToArray();

        string configuredModel = ProfileOrRootText(config, "model");
        string configuredEffort = Models.CleanEffort(ProfileOrRootText(config, "model_reasoning_effort"));
        string providerName = ProfileOrRootText(config, "model_provider");
        var providerConfig = providerName.Length > 0 ? At(At(config, "model_providers"), providerName) as Dictionary<string, object> : null;

        bool hasCatalogOverride = ProfileOrRootText(config, "model_catalog_json").Length > 0
            || Text(providerConfig, "model_catalog_url").Length > 0;

        string rawBaseUrl = "";
        bool isCustomProvider = false;
        if (providerName.Length > 0 && !String.Equals(providerName, "openai", StringComparison.OrdinalIgnoreCase)) {
            rawBaseUrl = Text(providerConfig, "base_url");
            isCustomProvider = rawBaseUrl.Length > 0;
        } else {
            rawBaseUrl = Text(config, "openai_base_url");
            if (rawBaseUrl.Length == 0) rawBaseUrl = (env("OPENAI_BASE_URL") ?? "").Trim();
            isCustomProvider = rawBaseUrl.Length > 0;
        }

        if (isCustomProvider && !hasCatalogOverride) {
            var endpoint = BuildEndpoint(rawBaseUrl, providerName, providerConfig, env, codexHome);
            if (endpoint != null) {
                Models.Choice[] apiModels = null;
                try { apiModels = (fetchProviderModels ?? FetchOpenAiModels)(endpoint); }
                catch (Exception) { apiModels = null; }
                if (apiModels != null && apiModels.Length > 0) {
                    var metaById = new Dictionary<string, Models.Choice>(StringComparer.OrdinalIgnoreCase);
                    foreach (var existing in baseList) {
                        if (!String.IsNullOrEmpty(existing.Id) && !metaById.ContainsKey(existing.Id)) metaById[existing.Id] = existing;
                    }
                    var merged = new List<Models.Choice>();
                    var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    foreach (var raw in apiModels) {
                        if (raw == null || !Models.Valid(raw.Id) || !seen.Add(raw.Id)) continue;
                        var one = Clone(raw);
                        Models.Choice meta;
                        if (metaById.TryGetValue(one.Id, out meta)) {
                            if (String.IsNullOrEmpty(one.Label) || String.Equals(one.Label, one.Id, StringComparison.Ordinal)) one.Label = meta.Label;
                            if (one.Efforts.Length == 0 && meta.Efforts.Length > 0) one.Efforts = meta.Efforts.ToArray();
                            if (String.IsNullOrEmpty(one.DefaultEffort)) one.DefaultEffort = meta.DefaultEffort;
                        }
                        one.IsDefault = false;
                        merged.Add(one);
                    }
                    if (merged.Count > 0) baseList = merged;
                }
            }
        }

        if (configuredModel.Length > 0 && Models.Valid(configuredModel)) {
            int found = baseList.FindIndex(c => String.Equals(c.Id, configuredModel, StringComparison.OrdinalIgnoreCase));
            foreach (var c in baseList) c.IsDefault = false;
            if (found >= 0) {
                baseList[found].IsDefault = true;
                if (configuredEffort.Length > 0 && (baseList[found].Efforts.Length == 0 || baseList[found].Efforts.Contains(configuredEffort))) {
                    baseList[found].DefaultEffort = configuredEffort;
                }
            } else {
                baseList.Insert(0, new Models.Choice {
                    Id = configuredModel,
                    Label = configuredModel,
                    Efforts = new string[0],
                    DefaultEffort = configuredEffort,
                    IsDefault = true
                });
            }
        }

        return baseList.ToArray();
    }

    static ProviderEndpoint BuildEndpoint(string rawBaseUrl, string providerName, Dictionary<string, object> providerConfig, Func<string, string> env, string codexHome) {
        Uri uri;
        if (!Uri.TryCreate((rawBaseUrl ?? "").Trim(), UriKind.Absolute, out uri)) return null;
        if ((uri.Scheme != Uri.UriSchemeHttps && uri.Scheme != Uri.UriSchemeHttp) || uri.UserInfo.Length != 0) return null;

        string key = "";
        string envKeyName = Text(providerConfig, "env_key");
        if (envKeyName.Length > 0) key = (env(envKeyName) ?? "").Trim();
        if (key.Length == 0) key = Text(providerConfig, "experimental_bearer_token");
        bool wantsOpenAiAuth = providerConfig == null || !false.Equals(At(providerConfig, "requires_openai_auth"));
        if (key.Length == 0 && (providerName.Length == 0 || String.Equals(providerName, "openai", StringComparison.OrdinalIgnoreCase) || wantsOpenAiAuth)) {
            key = (env("OPENAI_API_KEY") ?? "").Trim();
            if (key.Length == 0) key = ReadAuthApiKey(codexHome ?? CodexSessions.Home);
        }

        var headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        var staticHeaders = At(providerConfig, "http_headers") as Dictionary<string, object>;
        if (staticHeaders != null) {
            foreach (var pair in staticHeaders) {
                string val = pair.Value == null ? "" : Convert.ToString(pair.Value).Trim();
                if (!String.IsNullOrWhiteSpace(pair.Key) && val.Length > 0) headers[pair.Key.Trim()] = val;
            }
        }
        var envHeaders = At(providerConfig, "env_http_headers") as Dictionary<string, object>;
        if (envHeaders != null) {
            foreach (var pair in envHeaders) {
                string varName = pair.Value == null ? "" : Convert.ToString(pair.Value).Trim();
                string val = varName.Length > 0 ? (env(varName) ?? "").Trim() : "";
                if (!String.IsNullOrWhiteSpace(pair.Key) && val.Length > 0) headers[pair.Key.Trim()] = val;
            }
        }

        return new ProviderEndpoint { BaseUrl = uri, BearerKey = key, Headers = headers };
    }

    public static Models.Choice[] FetchOpenAiModels(ProviderEndpoint endpoint) {
        if (endpoint == null || endpoint.BaseUrl == null) return null;
        string path = endpoint.BaseUrl.AbsolutePath.TrimEnd('/');
        if (!path.EndsWith("/models", StringComparison.OrdinalIgnoreCase)) path += "/models";
        var modelsUri = new UriBuilder(endpoint.BaseUrl) { Path = path, Query = "", Fragment = "" }.Uri;
        try {
            using (var client = new HttpClient(new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false }) {
                Timeout = TimeSpan.FromSeconds(4),
                MaxResponseContentBufferSize = 512 * 1024
            })
            using (var request = new HttpRequestMessage(HttpMethod.Get, modelsUri)) {
                request.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
                if (endpoint.Headers != null) {
                    foreach (var pair in endpoint.Headers) {
                        if (String.Equals(pair.Key, "Authorization", StringComparison.OrdinalIgnoreCase)) {
                            request.Headers.TryAddWithoutValidation("Authorization", pair.Value);
                        } else {
                            request.Headers.TryAddWithoutValidation(pair.Key, pair.Value);
                        }
                    }
                }
                if (!String.IsNullOrWhiteSpace(endpoint.BearerKey) && request.Headers.Authorization == null) {
                    request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", endpoint.BearerKey.Trim());
                }
                using (var response = client.SendAsync(request).GetAwaiter().GetResult()) {
                    if (!response.IsSuccessStatusCode) return null;
                    string body = response.Content.ReadAsStringAsync().GetAwaiter().GetResult();
                    return ParseOpenAiModels(body);
                }
            }
        } catch (HttpRequestException) { } catch (OperationCanceledException) { } catch (FormatException) { } catch (InvalidOperationException) { }
        return null;
    }

    public static Models.Choice[] ParseOpenAiModels(string response) {
        if (String.IsNullOrWhiteSpace(response)) return null;
        object parsed;
        try { parsed = new JavaScriptSerializer { MaxJsonLength = 2 * 1024 * 1024 }.DeserializeObject(response); }
        catch (ArgumentException) { return null; }
        catch (InvalidOperationException) { return null; }

        IEnumerable items = parsed as IEnumerable;
        var dict = parsed as Dictionary<string, object>;
        if (dict != null) {
            object data;
            if (dict.TryGetValue("data", out data) && data is IEnumerable && !(data is string)) items = (IEnumerable)data;
            else if (dict.TryGetValue("models", out data) && data is IEnumerable && !(data is string)) items = (IEnumerable)data;
            else return null;
        }
        if (items == null || parsed is string) return null;

        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var choices = new List<Models.Choice>();
        foreach (object entry in items) {
            string id = "";
            string label = "";
            if (entry is string) {
                id = ((string)entry).Trim();
            } else {
                var obj = entry as Dictionary<string, object>;
                if (obj == null) continue;
                id = Text(obj, "id");
                if (id.Length == 0) id = Text(obj, "model");
                if (id.Length == 0) id = Text(obj, "name");
                label = Text(obj, "display_name");
                if (label.Length == 0) label = Text(obj, "displayName");
                if (label.Length == 0) label = Text(obj, "label");
            }
            if (!Models.Valid(id) || !seen.Add(id)) continue;
            choices.Add(new Models.Choice { Id = id, Label = label.Length > 0 ? label : id });
        }
        return choices.ToArray();
    }

    static string ReadAuthApiKey(string codexHome) {
        if (String.IsNullOrEmpty(codexHome)) return "";
        try {
            string authPath = Path.Combine(codexHome, "auth.json");
            if (!File.Exists(authPath)) return "";
            string text = File.ReadAllText(authPath, Encoding.UTF8);
            var parsed = new JavaScriptSerializer().DeserializeObject(text) as Dictionary<string, object>;
            return Text(parsed, "OPENAI_API_KEY");
        } catch (IOException) { } catch (UnauthorizedAccessException) { } catch (ArgumentException) { } catch (InvalidOperationException) { }
        return "";
    }

    static string CatalogPathFromConfig(string configPath, string codexHome) {
        try {
            if (!File.Exists(configPath)) return "";
            var info = new FileInfo(configPath);
            if (info.Length > 1024 * 1024) return "";
            string text = File.ReadAllText(configPath, Encoding.UTF8);
            var match = CatalogJsonLine.Match(text);
            if (!match.Success) return "";
            string raw = match.Groups[1].Success
                ? Regex.Unescape(match.Groups[1].Value)
                : match.Groups[2].Value;
            raw = (raw ?? "").Trim();
            if (raw.Length == 0) return "";
            if (raw.StartsWith("~/", StringComparison.Ordinal) || raw.StartsWith("~\\", StringComparison.Ordinal)) {
                raw = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), raw.Substring(2));
            } else if (!Path.IsPathRooted(raw)) {
                raw = Path.Combine(codexHome, raw);
            }
            return raw;
        } catch (IOException) { } catch (UnauthorizedAccessException) { } catch (ArgumentException) { }
        return "";
    }

    static string FileStamp(string path) {
        try {
            var info = new FileInfo(path);
            if (!info.Exists) return "0";
            return info.LastWriteTimeUtc.Ticks + ":" + info.Length;
        } catch (IOException) { } catch (UnauthorizedAccessException) { } catch (ArgumentException) { }
        return "0";
    }

    static string ProfileOrRootText(Dictionary<string, object> config, string key) {
        string profile = Text(config, "profile");
        if (profile.Length > 0) {
            var profileConfig = At(At(config, "profiles"), profile) as Dictionary<string, object>;
            string fromProfile = Text(profileConfig, key);
            if (fromProfile.Length > 0) return fromProfile;
        }
        return Text(config, key);
    }

    static Models.Choice Clone(Models.Choice c) {
        return new Models.Choice {
            Id = c.Id ?? "",
            Label = c.Label ?? "",
            Efforts = c.Efforts != null ? c.Efforts.ToArray() : new string[0],
            DefaultEffort = c.DefaultEffort ?? "",
            IsDefault = c.IsDefault
        };
    }

    static object At(object from, string key) {
        var d = from as Dictionary<string, object>;
        object v;
        return d != null && key != null && d.TryGetValue(key, out v) ? v : null;
    }

    static string Text(object from, string key) {
        object v = At(from, key);
        return v is string ? ((string)v).Trim() : "";
    }
}
}
