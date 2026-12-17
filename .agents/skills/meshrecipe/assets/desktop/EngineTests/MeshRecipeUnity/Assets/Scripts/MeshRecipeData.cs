using System;
using System.Linq;
using UnityEngine;

[Serializable] public class MRLevel { public int lod, triangles, min_pixels; }
[Serializable] public class MRMaterial {
    public string name, albedo_path, normal_path, mr_path, alpha_mode;
    public float[] base_color, emission;
    public float metallic, roughness, alpha_cutoff;
    public bool double_sided;
}
[Serializable] public class MRGroup { public string name, kind, parent; public string[] nodes; public float[] center, axis; }
[Serializable] public class MRCollider { public string group, shape; public float[] center, size, axis; public float radius, height; }
[Serializable] public class MRParts { public MRGroup[] groups; public MRCollider[] colliders; }
[Serializable] public class MRNode { public string name; public float[] center; }
[Serializable] public class MRConfig {
    public string source_manifest_sha256, source_root, results_root;
    public string recommended_mode;
    public int recommended_copies;
    public float radius, floor_y, cell_size;
    public float[] center;
    public MRLevel[] levels;
    public MRParts parts;
    public MRMaterial[] materials;
    public string[] node_names;
    public MRNode[] node_metadata;
}
public static class MRData {
    public const string Generated = "MeshRecipeGenerated/";
    public const string Rig = Generated + "Validation";
    public const string Recommended = Generated + "Recommended";
    public static MRConfig Load() {
        var source = Resources.Load<TextAsset>("asset-config");
        if (!source) throw new InvalidOperationException("Missing Resources/asset-config.json");
        var config = JsonUtility.FromJson<MRConfig>(source.text);
        if (config == null || config.levels == null || config.levels.Length != 4 || !(config.radius > 0))
            throw new InvalidOperationException("Expected four LODs and positive radius");
        int previous=1081;
        for(int i=0;i<config.levels.Length;i++) {
            var level=config.levels[i];
            if(level.lod!=i || level.min_pixels<0 || level.min_pixels>=previous || (i==3 && level.min_pixels!=0))
                throw new InvalidOperationException("Expected descending 1080p LOD thresholds ending at zero");
            previous=level.min_pixels;
        }
        if (string.IsNullOrEmpty(config.recommended_mode)) config.recommended_mode="lod";
        if (config.recommended_mode!="base" && config.recommended_mode!="lod" && config.recommended_mode!="combined")
            throw new InvalidOperationException("Unsupported placement mode "+config.recommended_mode);
        if(config.parts==null) config.parts=new MRParts();
        if(config.parts.groups==null) config.parts.groups=Array.Empty<MRGroup>();
        if(config.parts.colliders==null) config.parts.colliders=Array.Empty<MRCollider>();
        // Editor: Assets. Built player: Build/MeshRecipeUnity_Data.
        string project = System.IO.Path.GetFullPath(System.IO.Path.Combine(Application.dataPath, Application.isEditor ? ".." : "../.."));
        string run = DateTime.Now.ToString("yyyyMMdd-HHmmss-fff") + (Application.isEditor ? "-editor" : "-player");
        config.results_root = System.IO.Path.GetFullPath(System.IO.Path.Combine(project, "../../Runs/Unity",run));
        return config;
    }
    public static string Key(string value) {
        var s = new System.Text.StringBuilder();
        foreach(char c in value.ToLowerInvariant()) if(char.IsLetterOrDigit(c)) s.Append(c);
        return s.ToString();
    }
    public static Vector3 Vec(float[] v) => new Vector3(v[0],v[1],v[2]);
    public static string Piece(int lod,string name) => "LOD"+lod+"_"+Key(name);
    public static string Pivot(MRGroup group) => "Pivot_"+Key(group.name);

    // FBX can mirror the glTF X or Z axis. Use all named LOD0 centers instead
    // of assuming a left-front wheel exists on every asset.
    public static Vector3 InferSigns(MRConfig config, GameObject model) {
        if(config.node_metadata==null || config.node_metadata.Length==0)
            throw new InvalidOperationException("Missing LOD0 node metadata");
        var source=config.node_metadata.ToDictionary(n=>Key(n.name),n=>Vec(n.center));
        Vector3 product=Vector3.zero;
        var renderers=model.GetComponentsInChildren<MeshRenderer>(true);
        foreach(var r in renderers) product+=Vector3.Scale(source[Key(r.name)],r.bounds.center);
        if(renderers.Length!=source.Count || renderers.Select(r=>Key(r.name)).Distinct().Count()!=source.Count)
            throw new InvalidOperationException("Ambiguous LOD0 node bindings");
        var sign=new Vector3(product.x>0?1:-1,1,product.z<0?-1:1);
        float tolerance=Mathf.Max(.002f,config.radius*.02f);
        foreach(var r in renderers)
            if(Vector3.Distance(Vector3.Scale(source[Key(r.name)],sign),r.bounds.center)>tolerance)
                throw new InvalidOperationException("FBX coordinate mismatch at "+r.name);
        return sign;
    }
}
