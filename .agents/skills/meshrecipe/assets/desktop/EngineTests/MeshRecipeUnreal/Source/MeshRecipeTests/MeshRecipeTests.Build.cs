using UnrealBuildTool;
public class MeshRecipeTests : ModuleRules {
    public MeshRecipeTests(ReadOnlyTargetRules Target) : base(Target) {
        PCHUsage=PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[]{"Core","CoreUObject","Engine","InputCore","Json","JsonUtilities","RHI","RenderCore","ProceduralMeshComponent"});
    }
}
