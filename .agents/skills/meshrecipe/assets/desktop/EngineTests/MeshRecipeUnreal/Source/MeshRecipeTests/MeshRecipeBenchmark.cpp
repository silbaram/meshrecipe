#include "MeshRecipeBenchmark.h"
#include "Camera/CameraComponent.h"
#include "Camera/CameraActor.h"
#include "Components/StaticMeshComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/BoxComponent.h"
#include "Components/DirectionalLightComponent.h"
#include "Components/SkyLightComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/TextureCube.h"
#include "Engine/PostProcessVolume.h"
#include "Engine/Engine.h"
#include "Engine/World.h"
#include "Engine/GameViewportClient.h"
#include "Engine/LocalPlayer.h"
#include "GameFramework/PlayerController.h"
#include "Materials/MaterialInterface.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "HAL/FileManager.h"
#include "HAL/PlatformProcess.h"
#include "HAL/IConsoleManager.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "ProceduralMeshComponent.h"
#include "RHI.h"
#include "RHIStats.h"
#include "StaticMeshResources.h"
#include "SceneView.h"
#include "SceneManagement.h"
#include "UnrealClient.h"
#include "ShaderCompiler.h"
#include "CollisionQueryParams.h"
#include "Engine/OverlapResult.h"
#include "ImageUtils.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include "PhysicsEngine/BodyInstance.h"
#include "PhysicsEngine/BodySetup.h"

static TArray<TSharedPtr<FJsonValue>> Numbers(const FVector& V) {return {MakeShared<FJsonValueNumber>(V.X),MakeShared<FJsonValueNumber>(V.Y),MakeShared<FJsonValueNumber>(V.Z)};}
static TSharedPtr<FJsonObject> Obj(){return MakeShared<FJsonObject>();}
static void CVar(const TCHAR* Name,int Value){if(auto* C=IConsoleManager::Get().FindConsoleVariable(Name))C->Set(Value,ECVF_SetByCode);}

AMeshRecipeGameMode::AMeshRecipeGameMode(){DefaultPawnClass=nullptr;}
void AMeshRecipeGameMode::StartPlay(){Super::StartPlay();GetWorld()->SpawnActor<AMeshRecipeBenchmark>();}
AMeshRecipeBenchmark::AMeshRecipeBenchmark(){PrimaryActorTick.bCanEverTick=true;RootComponent=CreateDefaultSubobject<USceneComponent>(TEXT("Root"));}
FVector AMeshRecipeBenchmark::V(const TArray<TSharedPtr<FJsonValue>>& A,bool Scale) const {return CV(FVector(A[0]->AsNumber(),A[1]->AsNumber(),A[2]->AsNumber()),Scale);}
FVector AMeshRecipeBenchmark::CV(const FVector& A,bool Scale) const {return FVector(A[Perm[0]],A[Perm[1]],A[Perm[2]])*FVector(Signs[0],Signs[1],Signs[2])*(Scale?100:1);}

void AMeshRecipeBenchmark::BeginPlay(){
    Super::BeginPlay();Start=FPlatformTime::Seconds();FString Text;
    Output=FPaths::ConvertRelativePathToFull(FPaths::ProjectDir()/TEXT("../../Runs/Unreal")/FDateTime::Now().ToString(TEXT("%Y%m%d-%H%M%S-%s")));
    FParse::Value(FCommandLine::Get(),TEXT("MROutput="),Output);
    PhysicsOnly=FParse::Param(FCommandLine::Get(),TEXT("MRPhysicsOnly"));
    AutoMode=FParse::Param(FCommandLine::Get(),TEXT("MRAuto"));
    IFileManager::Get().MakeDirectory(*Output,true);
    Report=Obj();Checks=Obj();Report->SetStringField(TEXT("engine"),TEXT("Unreal"));Report->SetStringField(TEXT("version"),FEngineVersion::Current().ToString());
    Report->SetStringField(TEXT("status"),TEXT("running"));
    Report->SetStringField(TEXT("test_scope"),AutoMode?TEXT("auto"):PhysicsOnly?TEXT("physics"):TEXT("matrix"));
    for(const TCHAR* Field:{TEXT("capture_passed"),TEXT("physics_capture_passed"),TEXT("resolution_passed"),
            TEXT("bounds_passed"),TEXT("axis_passed"),TEXT("lod_roundtrip_passed"),TEXT("pivots_passed"),
            TEXT("colliders_passed"),TEXT("restored_passed"),TEXT("quality_passed")})
        Checks->SetBoolField(Field,false);
    Checks->SetNumberField(TEXT("captures_written"),0);
    if(!FFileHelper::LoadFileToString(Text,*(FPaths::ProjectContentDir()/TEXT("asset-config.json")))){
        Report->SetStringField(TEXT("error"),TEXT("asset-config.json not found"));
        Finish(false);
        return;
    }
    auto Reader=TJsonReaderFactory<>::Create(Text);
    if(!FJsonSerializer::Deserialize(Reader,Config) || !Config.IsValid() ||
        Config->GetArrayField(TEXT("center")).Num()!=3 ||
        !Config->HasTypedField<EJson::Number>(TEXT("floor_y")) ||
        (!AutoMode && !Config->HasTypedField<EJson::Object>(TEXT("parts")))){
        Report->SetStringField(TEXT("error"),TEXT("Missing or invalid source geometry configuration"));
        Finish(false);
        return;
    }
    Report->SetStringField(TEXT("gpu"),GRHIAdapterName);Report->SetStringField(TEXT("renderer"),GDynamicRHI?GDynamicRHI->GetName():TEXT("Unknown"));
    Report->SetStringField(TEXT("source_manifest_sha256"),Config->GetStringField(TEXT("source_manifest_sha256")));
    Report->SetStringField(TEXT("execution"),TEXT("UnrealEditor Development -game, standalone game world; not a packaged Shipping build"));
    Report->SetStringField(TEXT("memory_metric"),TEXT("DXGI QueryVideoMemoryInfo LOCAL CurrentUsage for this process at sample end"));
    Report->SetStringField(TEXT("draw_metric"),TEXT("GNumDrawCallsRHI; all passes, including shadows and post processing"));
    Report->SetStringField(TEXT("lod_observation"),TEXT("Engine ComputeStaticMeshLOD with active FSceneView; rendered screenshots retained"));
    Report->SetArrayField(TEXT("resolution"),{MakeShared<FJsonValueNumber>(1920),MakeShared<FJsonValueNumber>(1080)});
    Report->SetNumberField(TEXT("vsync"),0);Report->SetBoolField(TEXT("ray_tracing"),false);Report->SetBoolField(TEXT("dlss"),false);Report->SetBoolField(TEXT("nanite"),false);
    if (AutoMode){
        if (PhysicsOnly || !Config->TryGetStringField(TEXT("unreal_mode"), AutoStrategy)
            || !Config->TryGetNumberField(TEXT("recommended_copies"), AutoCopies)
            || AutoCopies<1 || AutoCopies>100 ||
            (AutoStrategy!=TEXT("base") && AutoStrategy!=TEXT("lod") && AutoStrategy!=TEXT("combined"))){
            Report->SetStringField(TEXT("error"),TEXT("Expected unreal_mode base/lod/combined and recommended_copies 1..100 for -MRAuto"));
            Finish(false);
            return;
        }
        Report->SetStringField(TEXT("auto_mode"),AutoStrategy);
        Report->SetNumberField(TEXT("recommended_copies"),AutoCopies);
    }
    for(auto X:Config->GetArrayField(TEXT("ue_permutation")))Perm.Add(X->AsNumber());
    for(auto X:Config->GetArrayField(TEXT("ue_signs")))Signs.Add(X->AsNumber());
    if(Perm.Num()!=3 || Signs.Num()!=3 || !Perm.Contains(0) || !Perm.Contains(1) || !Perm.Contains(2)
       || FMath::Abs(Signs[0])!=1 || FMath::Abs(Signs[1])!=1 || FMath::Abs(Signs[2])!=1){
        Finish(false);
        return;
    }
    Radius=Config->GetNumberField(TEXT("radius"))*100;
    Center=V(Config->GetArrayField(TEXT("center")));
    for(auto X:Config->GetArrayField(TEXT("ue_levels")))Levels.Add(LoadObject<UStaticMesh>(nullptr,*X->AsString()));
    NativeLOD=LoadObject<UStaticMesh>(nullptr,*Config->GetStringField(TEXT("ue_native_lod")));
    if(Levels.Num()!=4 || Levels.Contains(nullptr) || !NativeLOD || GRHIAdapterName.IsEmpty() ||
       Radius<=0 || Config->GetArrayField(TEXT("levels")).Num()!=4){Finish(false);return;}
    double PreviousPixels=1080.;
    for(const auto& Value:Config->GetArrayField(TEXT("levels"))){
        const auto LevelInfo=Value->AsObject();
        double Pixels=0;
        if(!LevelInfo.IsValid() || !LevelInfo->TryGetNumberField(TEXT("min_pixels"),Pixels)
           || Pixels<0 || Pixels>=PreviousPixels){
            Report->SetStringField(TEXT("error"),TEXT("invalid LOD screen limits"));
            Finish(false);
            return;
        }
        PreviousPixels=Pixels;
    }
    FString Dll=FPaths::ConvertRelativePathToFull(FPaths::ProjectDir()/TEXT("../Native/MeshRecipeDxgi.dll"));MemoryDll=FPlatformProcess::GetDllHandle(*Dll);
    if(MemoryDll)MemoryUsage=(MemoryFn)FPlatformProcess::GetDllExport(MemoryDll,TEXT("mr_gpu_local_usage_for"));
    CVar(TEXT("r.VSync"),0);CVar(TEXT("t.MaxFPS"),0);CVar(TEXT("t.IdleWhenNotForeground"),0);CVar(TEXT("r.MeshDrawCommands.DynamicInstancing"),0);CVar(TEXT("r.ScreenPercentage"),100);
    FString MaskPath=TEXT("/Game/MeshRecipe/Materials/M_Mask.M_Mask");
    Config->TryGetStringField(TEXT("ue_mask_material"),MaskPath);
    MaskMaterial=LoadObject<UMaterialInterface>(nullptr,*MaskPath);
    if(!MaskMaterial){Finish(false);return;}
    CVar(TEXT("r.ScreenshotDelegate"),1);
    UGameViewportClient::OnScreenshotCaptured().AddUObject(this,&AMeshRecipeBenchmark::ScreenshotCaptured);
    // A game map can begin before the local player and viewport are ready.
    WaitUntil=FPlatformTime::Seconds()+30;
    Save();
}

void AMeshRecipeBenchmark::Studio(){
    auto Controller=GetWorld()->GetFirstPlayerController();
    auto CameraActor=GetWorld()->SpawnActor<ACameraActor>();
    if(!Controller || !CameraActor || !CameraActor->GetCameraComponent()){Finish(false);return;}
    Camera=CameraActor->GetCameraComponent();
    Camera->SetFieldOfView(FMath::RadiansToDegrees(2*FMath::Atan(FMath::Tan(FMath::DegreesToRadians(21.0))*16/9)));
    Camera->SetAspectRatio(16.f/9);Camera->bConstrainAspectRatio=true;Controller->SetViewTarget(CameraActor);
    Sun=NewObject<UDirectionalLightComponent>(this);Sun->SetIntensity(3.5);Sun->SetLightColor(FLinearColor(1,.95,.88));Sun->SetupAttachment(RootComponent);Sun->SetWorldRotation(CV(FVector(.55,-1,-.42),false).Rotation());Sun->RegisterComponent();
    auto Fill=NewObject<UDirectionalLightComponent>(this);Fill->SetIntensity(1.5);Fill->SetLightColor(FLinearColor(.73,.87,1));Fill->SetCastShadows(false);Fill->SetupAttachment(RootComponent);Fill->SetWorldRotation(CV(FVector(-.8,-.45,.3),false).Rotation());Fill->RegisterComponent();
    auto Sky=NewObject<USkyLightComponent>(this);Sky->SourceType=SLS_SpecifiedCubemap;Sky->Cubemap=LoadObject<UTextureCube>(nullptr,TEXT("/Engine/EngineResources/DefaultTextureCube.DefaultTextureCube"));Sky->SetIntensity(.8);Sky->SetupAttachment(RootComponent);Sky->RegisterComponent();
    auto PP=GetWorld()->SpawnActor<APostProcessVolume>();
    if(!PP){Finish(false);return;}
    PP->bUnbound=true;PP->Settings.bOverride_AutoExposureMethod=true;PP->Settings.AutoExposureMethod=AEM_Manual;PP->Settings.bOverride_AutoExposureApplyPhysicalCameraExposure=true;PP->Settings.AutoExposureApplyPhysicalCameraExposure=false;
    FString FloorPath=TEXT("/Game/MeshRecipe/Materials/M_06graphite.M_06graphite");
    Config->TryGetStringField(TEXT("ue_floor_material"),FloorPath);
    auto Material=LoadObject<UMaterialInterface>(nullptr,*FloorPath);
    auto Plane=LoadObject<UStaticMesh>(nullptr,TEXT("/Engine/BasicShapes/Plane.Plane"));
    if(!Material || !Plane){Finish(false);return;}
    const double FloorY=Config->GetNumberField(TEXT("floor_y"));
    Floor=Mesh(Plane,FTransform(FQuat::Identity,CV(FVector(0,FloorY-.002*Radius/100,0)),FVector(Radius*3)),false);
    Floor->SetCastShadow(false);
    Floor->SetMaterial(0,Material);
    Floor->SetVisibility(false);Sun->SetCastShadows(false);OneCamera(2.85);
    auto B=Levels[0]->GetBounds();Checks->SetArrayField(TEXT("bounds_origin_cm"),Numbers(B.Origin));Checks->SetArrayField(TEXT("bounds_extent_cm"),Numbers(B.BoxExtent));
    Checks->SetNumberField(TEXT("native_sphere_radius_cm"),B.SphereRadius);Checks->SetNumberField(TEXT("source_aabb_radius_cm"),Radius);
    // The manifest radius is the AABB half-diagonal, not the UE mesh's bounding sphere.
    Checks->SetBoolField(TEXT("bounds_passed"),FMath::Abs(B.Origin.Z-B.BoxExtent.Z-FloorY*100)<.2
        && B.Origin.Equals(Center,.2) && FMath::Abs(B.BoxExtent.Size()-Radius)<.2);
    Checks->SetBoolField(TEXT("axis_passed"),Perm[2]==1 && Signs[2]==1 && B.BoxExtent.Z>0
        && FMath::Abs(B.BoxExtent.Z-(Center.Z-FloorY*100))<.2);
}
UStaticMeshComponent* AMeshRecipeBenchmark::Mesh(UStaticMesh* Asset,const FTransform& Transform,bool Track){
    auto C=NewObject<UStaticMeshComponent>(this);C->SetStaticMesh(Asset);C->SetMobility(EComponentMobility::Movable);C->SetCollisionEnabled(ECollisionEnabled::NoCollision);C->SetupAttachment(RootComponent);C->SetWorldTransform(Transform);C->RegisterComponent();AddInstanceComponent(C);if(Track)Fleet.Add(C);return C;
}
void AMeshRecipeBenchmark::ClearFleet(){for(auto C:Fleet)if(C)C->DestroyComponent();Fleet.Empty();QualityMesh=nullptr;}
void AMeshRecipeBenchmark::OneCamera(double Distance){Camera->ProjectionMode=ECameraProjectionMode::Perspective;Camera->GetOwner()->SetActorLocation(Center+CV(FVector(0,.31,1),false).GetSafeNormal()*Distance*Radius);Camera->GetOwner()->SetActorRotation((Center-Camera->GetComponentLocation()).Rotation());}
void AMeshRecipeBenchmark::Arrange(int Copies,const FString& Mode){
    ClearFleet();Floor->SetVisibility(true);Sun->SetCastShadows(true);
    int Cols=Copies==1?1:Copies<=10?FMath::Min(5,Copies):10;
    int Rows=(Copies+Cols-1)/Cols;
    double Tilt=Copies==1?.34:.57;
    if(Copies==1)OneCamera(2.85);else {double H=FMath::Max((Rows-1)*3.3*FMath::Sin(Tilt)+2.05,Cols*2.12*9/16.)*1.07;Camera->ProjectionMode=ECameraProjectionMode::Orthographic;Camera->OrthoWidth=H*Radius*16/9;Camera->GetOwner()->SetActorLocation(Center+CV(FVector(0,FMath::Sin(Tilt),FMath::Cos(Tilt)),false)*27*Radius);Camera->GetOwner()->SetActorRotation((Center-Camera->GetComponentLocation()).Rotation());}
    UStaticMesh* Asset=(Mode==TEXT("lod")||Mode==TEXT("combined"))?NativeLOD:Levels[0];FQuat Rotation(CV(FVector(0,1,0),false).GetSafeNormal(),-.59);
    UInstancedStaticMeshComponent* Instances=nullptr;
    if(Mode==TEXT("instanced")||Mode==TEXT("combined")){Instances=NewObject<UInstancedStaticMeshComponent>(this);Instances->SetStaticMesh(Asset);Instances->SetMobility(EComponentMobility::Movable);Instances->SetCollisionEnabled(ECollisionEnabled::NoCollision);Instances->SetupAttachment(RootComponent);Instances->RegisterComponent();AddInstanceComponent(Instances);Fleet.Add(Instances);}
    for(int I=0;I<Copies;I++){FVector P=CV(FVector((I%Cols-(Cols-1)*.5)*2.12,0,(I/Cols-(Rows-1)*.5)*3.3),false)*Radius+Center-Rotation.RotateVector(Center);FTransform Transform(Rotation,P);if(Instances)Instances->AddInstance(Transform,true);else Mesh(Asset,Transform);}
}
// All pixel comparisons run outside timed samples. The absent-object frame uses
// exactly the same camera and light setup, so a textured floor cannot pass as a vehicle.
namespace {
struct FMRPoseMetrics {
    int Visible=0;
    int Changed=0;
    bool Passed=false;
};
static FMRPoseMetrics ComparePose(const FColor* Image,const FColor* Background,const FColor* Rest,
                                  int Count,int PoseIndex,int MotionPixels,bool HasPivots){
    auto Different=[](const FColor& A,const FColor& B){
        return A.R>B.R+20 || B.R>A.R+20 || A.G>B.G+20 || B.G>A.G+20 || A.B>B.B+20 || B.B>A.B+20;
    };
    FMRPoseMetrics Result;
    if(!Image || !Background || Count<=0 || PoseIndex<0 || PoseIndex>2 || (PoseIndex>0 && !Rest))return Result;
    int Low=255,High=0;
    for(int I=0;I<Count;++I){
        const FColor& C=Image[I];
        int Luma=(C.R+2*C.G+C.B)/4;
        if(Luma<Low)Low=Luma;
        if(Luma>High)High=Luma;
        if(Different(C,Background[I]))++Result.Visible;
        if(Rest && Different(C,Rest[I]))++Result.Changed;
    }
    // Require non-flat content over 0.1% of the frame, a visible movement
    // (>0.01%), then a return much closer to rest than the moving pose.
    Result.Passed=High-Low>8 && Result.Visible>Count/1000;
    if(PoseIndex==1 && HasPivots)Result.Passed&=Result.Changed>Count/10000;
    if(PoseIndex==2)Result.Passed&=Result.Changed<=Count/100 &&
        (!HasPivots || (MotionPixels>Count/10000 && Result.Changed*4<MotionPixels));
    return Result;
}
}

void AMeshRecipeBenchmark::CaptureError(const FString& Message){
    UE_LOG(LogTemp,Error,TEXT("MeshRecipe capture failed: %s (%s)"),*Message,*PendingScreenshot);
    Checks->SetStringField(TEXT("capture_error"),Message);
    Checks->SetStringField(TEXT("failed_capture"),PendingScreenshot);
    Finish(false);
}

void AMeshRecipeBenchmark::Screenshot(const FString& Name){
    if(!PendingScreenshot.IsEmpty() || FScreenshotRequest::IsScreenshotRequested()){
        CaptureError(TEXT("overlapping screenshot requests"));
        return;
    }
    PendingScreenshot=Name;
    PendingQuality=Phase==1;
    PendingMask=Index%2==1;
    PendingView=Index/8;
    PendingLOD=(Index%8)/2;
    CaptureDeadline=FPlatformTime::Seconds()+30;
    FScreenshotRequest::RequestScreenshot(Output/(Name+TEXT(".png")),false,false);
}

bool AMeshRecipeBenchmark::RecordPose(const FString& Name,const TArray<FColor>& Colors){
    // Stage -1 is the empty scene. Every subsequent stage must match its saved filename.
    if(PhysicsCaptures.Num()!=Stage+1 || Stage < -1 || Stage>2)return false;
    const FString ExpectedName=Stage<0 ? FString(TEXT("physics_background")) : FString::Printf(TEXT("physics_pose_%d"),Stage);
    if(Name!=ExpectedName)return false;
    auto Record=Obj();
    Record->SetStringField(TEXT("file"),Name+TEXT(".png"));
    Record->SetNumberField(TEXT("stage"),Stage);
    bool Valid=true;
    if(Stage<0){
        PhysicsBackground=Colors;
    }else{
        if(PhysicsBackground.Num()!=Colors.Num() || (Stage>0 && RestImage.Num()!=Colors.Num()))return false;
        const auto Metrics=ComparePose(Colors.GetData(),PhysicsBackground.GetData(),Stage>0?RestImage.GetData():nullptr,
                                       Colors.Num(),Stage,MotionPixels,Pivots.Num()>0);
        Record->SetNumberField(TEXT("visible_pixels"),Metrics.Visible);
        Record->SetNumberField(TEXT("changed_from_rest"),Metrics.Changed);
        Record->SetNumberField(TEXT("angle_rad"),Stage==1?.43:0);
        Valid=Metrics.Passed;
        if(Stage==0)RestImage=Colors;
        if(Stage==1)MotionPixels=Metrics.Changed;
    }
    Record->SetBoolField(TEXT("passed"),Valid);
    PhysicsCaptures.Add(MakeShared<FJsonValueObject>(Record));
    Checks->SetArrayField(TEXT("physics_captures"),PhysicsCaptures);
    if(Stage==2)Checks->SetBoolField(TEXT("physics_capture_passed"),Valid);
    return Valid;
}

void AMeshRecipeBenchmark::ScreenshotCaptured(int32 Width,int32 Height,const TArray<FColor>& Colors){
    if(Done || PendingScreenshot.IsEmpty())return;
    const bool DimensionsOK=Width==1920 && Height==1080 && Colors.Num()==Width*Height;
    Checks->SetBoolField(TEXT("resolution_passed"),DimensionsOK);
    if(!DimensionsOK){CaptureError(TEXT("invalid screenshot dimensions"));return;}
    TArray64<uint8> PNG;
    FImageUtils::PNGCompressImageArray(Width,Height,Colors,PNG);
    if(PNG.Num()==0 || !FFileHelper::SaveArrayToFile(PNG,*(Output/(PendingScreenshot+TEXT(".png"))))){
        CaptureError(TEXT("PNG encode or write failed"));
        return;
    }
    if(Phase==3 && !RecordPose(PendingScreenshot,Colors)){
        CaptureError(TEXT("missing, static, misordered or unrestored pose"));
        return;
    }
    const FString SavedName=PendingScreenshot;
    PendingScreenshot.Reset();
    Checks->SetNumberField(TEXT("captures_written"),++CompletedCaptures);
    if(!PendingQuality)return;
    if(!PendingMask){CurrentColor=Colors;if(PendingLOD==0)ReferenceColor=Colors;return;}
    if(PendingLOD==0)ReferenceMask=Colors;
    int64 Union=0,Overlap=0,Total=0,Holes=0,Changed=0;
    auto White=[](const FColor& C){return C.R>128||C.G>128||C.B>128;};
    for(int I=0;I<Colors.Num();I++){bool A=White(ReferenceMask[I]),B=White(Colors[I]);if(!A&&!B)continue;Union++;if(A&&B){Overlap++;int D=FMath::Abs((int)ReferenceColor[I].R-CurrentColor[I].R)+FMath::Abs((int)ReferenceColor[I].G-CurrentColor[I].G)+FMath::Abs((int)ReferenceColor[I].B-CurrentColor[I].B);Total+=D;if(D>150)Changed++;}else if(A&&I>Width*2&&I<Colors.Num()-Width*2&&I%Width>2&&I%Width<Width-3&&White(ReferenceMask[I-2])&&White(ReferenceMask[I+2])&&White(ReferenceMask[I-2*Width])&&White(ReferenceMask[I+2*Width]))Holes++;}
    double IoU=(double)Overlap/FMath::Max<int64>(1,Union),MAE=(double)Total/FMath::Max<int64>(1,765*Overlap),Loss=(double)Holes/FMath::Max<int64>(1,Union),Fraction=(double)Changed/FMath::Max<int64>(1,Overlap);
    double MinIoU[]={1,.98,.96,.93},MaxMAE[]={0,.04,.065,.09},MaxHole[]={0,.001,.003,.006},MaxChanged[]={0,.05,.08,.10};
    bool Good=Overlap>100&&IoU>=MinIoU[PendingLOD]&&MAE<=MaxMAE[PendingLOD]&&Loss<=MaxHole[PendingLOD]&&Fraction<=MaxChanged[PendingLOD];
    auto Q=Obj();Q->SetNumberField(TEXT("view"),PendingView);Q->SetNumberField(TEXT("lod"),PendingLOD);Q->SetNumberField(TEXT("iou"),IoU);Q->SetNumberField(TEXT("mae"),MAE);Q->SetNumberField(TEXT("inner_loss"),Loss);Q->SetNumberField(TEXT("changed_fraction"),Fraction);Q->SetBoolField(TEXT("passed"),Good);Q->SetStringField(TEXT("mask"),SavedName+TEXT(".png"));Images.Add(MakeShared<FJsonValueObject>(Q));
    if(Images.Num()==12){
        bool AllGood=true;
        for(const auto& Image:Images)AllGood&=Image->AsObject()->GetBoolField(TEXT("passed"));
        Checks->SetBoolField(TEXT("quality_passed"),AllGood);
    }
    Save();
}
int AMeshRecipeBenchmark::NativeLevel(UStaticMeshComponent* Component){
    if(!Component || !Component->GetStaticMesh() || !Component->GetStaticMesh()->GetRenderData()
        || !GEngine || !GEngine->GameViewport || !GEngine->GameViewport->Viewport)return -1;
    auto Controller=GetWorld()->GetFirstPlayerController();
    auto Player=Controller?Controller->GetLocalPlayer():nullptr;
    if(!Player)return -1;
    FSceneViewFamilyContext Family(FSceneViewFamily::ConstructionValues(GEngine->GameViewport->Viewport,GetWorld()->Scene,FEngineShowFlags(ESFIM_Game)).SetRealtimeUpdate(true));
    FVector Location;FRotator Rotation;auto View=Player->CalcSceneView(&Family,Location,Rotation,GEngine->GameViewport->Viewport);
    auto Bounds=Component->Bounds;
    if(auto Instances=Cast<UInstancedStaticMeshComponent>(Component)){FTransform Transform;if(Instances->GetInstanceTransform(0,Transform,true))Bounds=Component->GetStaticMesh()->GetBounds().TransformBy(Transform);}
    return View?ComputeStaticMeshLOD(Component->GetStaticMesh()->GetRenderData(),Bounds.Origin,Bounds.SphereRadius,*View,0):-1;
}

bool AMeshRecipeBenchmark::MakePhysics(){
    SetActorEnableCollision(true);
    const auto Parts=Config->GetObjectField(TEXT("parts"));
    if(!Parts.IsValid() || !Parts->HasTypedField<EJson::Array>(TEXT("groups")) ||
        !Parts->HasTypedField<EJson::Array>(TEXT("colliders")))return false;
    const auto& Groups=Parts->GetArrayField(TEXT("groups"));
    const auto& SourceMeshes=Config->GetArrayField(TEXT("ue_parts"));
    const auto& Colliders=Parts->GetArrayField(TEXT("colliders"));
    // Automatic pivot discovery may yield no movable parts for a static asset.
    bool CollidersEnabled=false;
    if(Parts->TryGetBoolField(TEXT("colliders_enabled"),CollidersEnabled) && CollidersEnabled && Colliders.IsEmpty())return false;
    if(SourceMeshes.IsEmpty() || SourceMeshes.Num()!=Config->GetArrayField(TEXT("node_metadata")).Num())return false;
    TMap<FString,FString> GroupByNode;
    for(const auto& Value:Groups){
        auto G=Value->AsObject();
        if(!G.IsValid() || G->GetArrayField(TEXT("center")).Num()!=3 ||
           G->GetArrayField(TEXT("axis")).Num()!=3 || V(G->GetArrayField(TEXT("axis")),false).IsNearlyZero())return false;
        const FString Parent=G->GetStringField(TEXT("parent")), Name=G->GetStringField(TEXT("name"));
        if(Name.IsEmpty() || Pivots.Contains(Name) || (!Parent.IsEmpty() && !Pivots.Contains(Parent)))return false;
        auto Pivot=NewObject<USceneComponent>(this);
        Pivot->SetMobility(EComponentMobility::Movable);
        Pivot->RegisterComponent();
        Pivot->SetWorldLocation(V(G->GetArrayField(TEXT("center"))));
        Pivot->AttachToComponent(Parent.IsEmpty()?RootComponent.Get():Pivots[Parent],FAttachmentTransformRules::KeepWorldTransform);
        Pivots.Add(Name,Pivot);
        PhysicsComponents.Add(Pivot);
        for(const auto& Node:G->GetArrayField(TEXT("nodes"))){
            if(GroupByNode.Contains(Node->AsString()))return false;
            GroupByNode.Add(Node->AsString(),Name);
        }
    }
    TSet<FString> Loaded;
    for(const auto& Value:SourceMeshes){
        auto Part=Value->AsObject();
        if(!Part.IsValid())return false;
        const FString Name=Part->GetStringField(TEXT("name"));
        auto Asset=LoadObject<UStaticMesh>(nullptr,*Part->GetStringField(TEXT("asset")));
        if(!Asset || Loaded.Contains(Name))return false;
        Loaded.Add(Name);
        auto Component=Mesh(Asset,FTransform::Identity,false);
        Originals.Add(Component,Component->GetComponentTransform());
        if(const FString* Group=GroupByNode.Find(Name)){
            Component->AttachToComponent(Pivots[*Group],FAttachmentTransformRules::KeepWorldTransform);
            Membership.Add(Component,*Group);
        }
        PhysicsComponents.Add(Component);
    }
    if(Membership.Num()!=GroupByNode.Num())return false;
    for(const auto& Value:Colliders){
        auto Row=Value->AsObject();
        if(!Row.IsValid() || Row->GetArrayField(TEXT("center")).Num()!=3)return false;
        const FString ShapeType=Row->GetStringField(TEXT("shape"));
        if(ShapeType==TEXT("box")){
            if(Row->GetArrayField(TEXT("size")).Num()!=3)return false;
        }else if(ShapeType!=TEXT("cylinder") || Row->GetArrayField(TEXT("axis")).Num()!=3 ||
                 V(Row->GetArrayField(TEXT("axis")),false).IsNearlyZero() ||
                 Row->GetNumberField(TEXT("radius"))<=0 || Row->GetNumberField(TEXT("height"))<=0)return false;
        FString Group=Row->GetStringField(TEXT("group"));
        if(!Group.IsEmpty() && !Pivots.Contains(Group))return false;
        UPrimitiveComponent* Shape;
        if(Row->GetStringField(TEXT("shape"))==TEXT("box")){auto Box=NewObject<UBoxComponent>(this);Box->SetBoxExtent(V(Row->GetArrayField(TEXT("size"))).GetAbs()*.5);Shape=Box;}
        else {auto Cylinder=NewObject<UProceduralMeshComponent>(this);TArray<FVector> Vertices;TArray<int32> Triangles;double R=Row->GetNumberField(TEXT("radius"))*100,H=Row->GetNumberField(TEXT("height"))*100;for(int Y=0;Y<2;Y++)for(int I=0;I<32;I++){double A=I*2*PI/32;Vertices.Add(FVector(R*FMath::Cos(A),R*FMath::Sin(A),(Y-.5)*H));}for(int I=0;I<32;I++){int J=(I+1)%32;Triangles.Append({I,J,32+I,J,32+J,32+I});if(I>0&&I<31)Triangles.Append({0,I+1,I,32,32+I,32+I+1});}Cylinder->bUseComplexAsSimpleCollision=false;Cylinder->CreateMeshSection(0,Vertices,Triangles,TArray<FVector>(),TArray<FVector2D>(),TArray<FColor>(),TArray<FProcMeshTangent>(),false);Cylinder->AddCollisionConvexMesh(Vertices);Cylinder->GetBodySetup()->CollisionTraceFlag=CTF_UseSimpleAsComplex;Shape=Cylinder;}
        Shape->SetMobility(EComponentMobility::Movable);Shape->SetWorldLocation(V(Row->GetArrayField(TEXT("center"))));if(Row->GetStringField(TEXT("shape"))!=TEXT("box"))Shape->SetWorldRotation(FQuat::FindBetweenNormals(FVector::UpVector,V(Row->GetArrayField(TEXT("axis")),false).GetSafeNormal()));
        Shape->SetCollisionProfileName(TEXT("BlockAllDynamic"));Shape->SetCollisionEnabled(ECollisionEnabled::QueryOnly);Shape->SetCollisionObjectType(ECC_WorldDynamic);Shape->SetCollisionResponseToAllChannels(ECR_Block);Shape->SetGenerateOverlapEvents(true);Shape->SetHiddenInGame(true);Shape->RegisterComponent();Shape->AttachToComponent(Group.IsEmpty()?RootComponent.Get():Pivots[Group],FAttachmentTransformRules::KeepWorldTransform);AddInstanceComponent(Shape);Shape->RecreatePhysicsState();PhysicsComponents.Add(Shape);Shapes.Add(Shape);
    }
    Checks->SetNumberField(TEXT("pivots"),Pivots.Num());
    Checks->SetNumberField(TEXT("colliders"),Shapes.Num());
    Checks->SetNumberField(TEXT("physics_mesh_parts"),Originals.Num());
    Checks->SetBoolField(TEXT("pivots_passed"),Pivots.Num()==Groups.Num() && Originals.Num()==SourceMeshes.Num());
    Checks->SetBoolField(TEXT("colliders_passed"),Shapes.Num()==Colliders.Num());
    Checks->SetNumberField(TEXT("max_pose_error_cm"),0);
    return true;
}
void AMeshRecipeBenchmark::Pose(double Angle){for(auto Value:Config->GetObjectField(TEXT("parts"))->GetArrayField(TEXT("groups"))){auto G=Value->AsObject();Pivots[G->GetStringField(TEXT("name"))]->SetRelativeRotation(FQuat(V(G->GetArrayField(TEXT("axis")),false).GetSafeNormal(),Angle));}}
FVector AMeshRecipeBenchmark::Expected(FVector Point,FString Group,double Angle)const{
    auto Groups=Config->GetObjectField(TEXT("parts"))->GetArrayField(TEXT("groups"));while(!Group.IsEmpty()){for(auto Value:Groups){auto G=Value->AsObject();if(G->GetStringField(TEXT("name"))==Group){FVector Pivot=V(G->GetArrayField(TEXT("center")));Point=Pivot+FQuat(V(G->GetArrayField(TEXT("axis")),false).GetSafeNormal(),Angle).RotateVector(Point-Pivot);Group=G->GetStringField(TEXT("parent"));break;}}}return Point;
}
bool AMeshRecipeBenchmark::CheckPhysics(double Angle){
    bool Good=true,Hits=true;double Error=Checks->GetNumberField(TEXT("max_pose_error_cm"));for(auto Pair:Originals){FString Group=Membership.FindRef(Pair.Key);double D=FVector::Distance(Expected(Pair.Value.GetLocation(),Group,Angle),Pair.Key->GetComponentLocation());Error=FMath::Max(Error,D);Good&=D<.01;}
    TArray<TSharedPtr<FJsonValue>> Details;
    const auto& Rows=Config->GetObjectField(TEXT("parts"))->GetArrayField(TEXT("colliders"));
    for(int I=0;I<Rows.Num();I++){
        auto Row=Rows[I]->AsObject();
        const FVector Point=Expected(V(Row->GetArrayField(TEXT("center"))),Row->GetStringField(TEXT("group")),Angle);
        const auto Probe=FCollisionShape::MakeSphere(1.0);
        TArray<FOverlapResult> Overlaps;
        GetWorld()->OverlapMultiByObjectType(Overlaps,Point,FQuat::Identity,FCollisionObjectQueryParams::AllObjects,Probe);
        bool Found=false;
        for(auto& Overlap:Overlaps)Found|=Overlap.Component.Get()==Shapes[I];
        const bool Direct=Shapes[I]->OverlapComponent(Point,FQuat::Identity,Probe);
        const bool State=Shapes[I]->IsPhysicsStateCreated();
        const bool ValidBody=Shapes[I]->GetBodyInstance() && Shapes[I]->GetBodyInstance()->IsValidBodyInstance();
        Hits&=Found && Direct && State && ValidBody;
        Good&=FVector::Distance(Point,Shapes[I]->GetComponentLocation())<.01;
        auto Detail=Obj();
        Detail->SetNumberField(TEXT("index"),I);
        Detail->SetStringField(TEXT("shape"),Row->GetStringField(TEXT("shape")));
        Detail->SetBoolField(TEXT("world_query_hit"),Found);
        Detail->SetBoolField(TEXT("direct_query_hit"),Direct);
        Detail->SetBoolField(TEXT("physics_state"),State);
        Detail->SetBoolField(TEXT("valid_body"),ValidBody);
        Details.Add(MakeShared<FJsonValueObject>(Detail));
    }
    Checks->SetArrayField(FString::Printf(TEXT("physics_stage_%d"),Stage),Details);Checks->SetNumberField(TEXT("probe_radius_cm"),1.0);
    Checks->SetNumberField(TEXT("max_pose_error_cm"),Error);
    Checks->SetBoolField(TEXT("pivots_passed"),Checks->GetBoolField(TEXT("pivots_passed"))&&Good);
    Checks->SetBoolField(TEXT("colliders_passed"),Checks->GetBoolField(TEXT("colliders_passed"))&&Hits);
    if(Stage==2)Checks->SetBoolField(TEXT("restored_passed"),Angle==0 && Good && Hits);
    return Good&&Hits;
}
void AMeshRecipeBenchmark::TickPhysics(double Now){
    if(Setup){
        ClearFleet();
        Floor->SetVisibility(true);
        Sun->SetCastShadows(false);
        OneCamera(2.85);
        Stage=-1;
        WaitUntil=Now+.5;
        Setup=false;
        return;
    }
    // A request queues an end-of-frame readback. Never mutate or destroy
    // components until the corresponding callback has validated and saved it.
    if(PhysicsCaptures.Num()==Stage+2){
        ++Stage;
        if(Stage==3){
            for(auto C:PhysicsComponents)if(C)C->DestroyComponent();
            PhysicsComponents.Empty();
            RestImage.Empty();
            PhysicsBackground.Empty();
            Save();
            if(Done)return;
            if(PhysicsOnly){
                Finish(Checks->GetBoolField(TEXT("bounds_passed")) && Checks->GetBoolField(TEXT("axis_passed"))
                    && Checks->GetBoolField(TEXT("pivots_passed")) && Checks->GetBoolField(TEXT("colliders_passed"))
                    && Checks->GetBoolField(TEXT("restored_passed")));
                return;
            }
            Phase=4;
            Index=0;
            Setup=true;
            return;
        }
        if(Stage==0 && !MakePhysics()){
            CaptureError(TEXT("invalid physics meshes or pivot hierarchy"));
            return;
        }
        Pose(Stage==1?.43:0);
        WaitUntil=Now+.5;
        return;
    }
    if(Now<WaitUntil)return;
    if(Stage<0){
        Screenshot(TEXT("physics_background"));
        return;
    }
    CheckPhysics(Stage==1?.43:0);
    Screenshot(FString::Printf(TEXT("physics_pose_%d"),Stage));
}

void AMeshRecipeBenchmark::Save(){
    if(!Report)return;
    Report->SetObjectField(TEXT("checks"),Checks);
    Report->SetArrayField(TEXT("results"),Results);
    Report->SetArrayField(TEXT("images"),Images);
    Report->SetArrayField(TEXT("native_lod_order"),LODOrder);
    FString Text;
    auto Writer=TJsonWriterFactory<TCHAR,TPrettyJsonPrintPolicy<TCHAR>>::Create(&Text);
    const FString File=Output/(AutoMode?TEXT("auto-result.json"):TEXT("results.json"));
    if(!FJsonSerializer::Serialize(Report.ToSharedRef(),Writer) ||
       !FFileHelper::SaveStringToFile(Text,*File,FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM)){
        UE_LOG(LogTemp,Error,TEXT("Could not write %s"),*File);
        UGameViewportClient::OnScreenshotCaptured().RemoveAll(this);
        Done=true;
        if(!GIsEditor)FPlatformMisc::RequestExitWithStatus(false,1);
    }
}
void AMeshRecipeBenchmark::Finish(bool Passed){
    if(Done)return;
    UGameViewportClient::OnScreenshotCaptured().RemoveAll(this);
    if(Report){
        const int RequiredCaptures=AutoMode?1:PhysicsOnly?4:(24+7+4+8);
        const bool Captured=CompletedCaptures==RequiredCaptures && PendingScreenshot.IsEmpty()
            && Checks->GetBoolField(TEXT("resolution_passed"))
            && (AutoMode || Checks->GetBoolField(TEXT("physics_capture_passed")));
        Checks->SetBoolField(TEXT("capture_passed"),Captured);
        Passed&=Captured;
        bool HasMemory=Results.Num()==(AutoMode?1:16);
        for(const auto& V:Results)HasMemory&=V->AsObject()->GetNumberField(TEXT("video_local_mib"))>=0;
        Report->SetStringField(TEXT("status"),!Passed?TEXT("failed"):AutoMode?TEXT("auto_measured"):
            PhysicsOnly?TEXT("physics_only_passed"):HasMemory?TEXT("passed_after_automatic_setup"):TEXT("passed_without_memory"));
        Save();
        if(Done)return;
    }
    Done=true;
    if(!GIsEditor)FPlatformMisc::RequestExitWithStatus(false,Passed?0:1);
}

void AMeshRecipeBenchmark::Tick(float DeltaSeconds){
    Super::Tick(DeltaSeconds);
    if(Done||!Config)return;
    double Now=FPlatformTime::Seconds();
    if(!PendingScreenshot.IsEmpty()){
        if(Now>CaptureDeadline)CaptureError(TEXT("screenshot callback timed out"));
        return;
    }
    if(Now-Start>900){
        Report->SetStringField(TEXT("error"),TEXT("benchmark timed out"));
        Finish(false);
        return;
    }
    auto Controller=GetWorld()->GetFirstPlayerController();
    if(!Controller || !Controller->GetLocalPlayer() || !GEngine || !GEngine->GameViewport ||
       !GEngine->GameViewport->Viewport){
        if(Camera || Now>WaitUntil){
            Report->SetStringField(TEXT("error"),TEXT("local player or game viewport unavailable"));
            Finish(false);
        }
        return;
    }
    if(Phase==0){
        if(!Camera){
            Studio();
            if(Done)return;
            if(!Checks->GetBoolField(TEXT("bounds_passed")) || !Checks->GetBoolField(TEXT("axis_passed"))){
                Report->SetStringField(TEXT("error"),TEXT("source geometry bounds or axis mismatch"));
                Finish(false);
                return;
            }
            WaitUntil=FPlatformTime::Seconds()+5;
            Save();
            return;
        }
        if(Now<WaitUntil||(GShaderCompilingManager&&GShaderCompilingManager->IsCompiling()))return;
        Phase=AutoMode?4:PhysicsOnly?3:1;
        Index=0;
        Setup=true;
    }
    if(Phase==1){if(Index==24){Phase=2;Index=0;Setup=true;return;}int View=Index/8,LOD=(Index%8)/2;bool Mask=Index%2==1;
        if(Setup){if(!Mask){ClearFleet();QualityMesh=Mesh(NativeLOD,FTransform::Identity);QualityMesh->SetForcedLodModel(LOD+1);}else for(int I=0;I<NativeLOD->GetStaticMaterials().Num();I++)QualityMesh->SetMaterial(I,MaskMaterial);Floor->SetVisibility(false);Sun->SetCastShadows(false);FVector Directions[]={FVector(0,.33,1),FVector(1,.22,-.65),FVector(-1,.7,-1)};Camera->ProjectionMode=ECameraProjectionMode::Orthographic;Camera->OrthoWidth=2.4*Radius*16/9;Camera->GetOwner()->SetActorLocation(Center+CV(Directions[View],false).GetSafeNormal()*5*Radius);Camera->GetOwner()->SetActorRotation((Center-Camera->GetComponentLocation()).Rotation());WaitUntil=Now+.5;Setup=false;return;}
        if(Now<WaitUntil)return;FString Name=FString::Printf(TEXT("quality_view%d_lod%d%s"),View,LOD,Mask?TEXT("_mask"):TEXT(""));Screenshot(Name);Index++;Setup=true;return;}
    if(Phase==2){static int Order[]={0,1,2,3,2,1,0};if(Index==7){bool Good=true;for(int I=0;I<7;I++)Good&=(int)LODOrder[I]->AsNumber()==Order[I];Checks->SetBoolField(TEXT("lod_roundtrip_passed"),Good);ClearFleet();Phase=3;Stage=0;Setup=true;return;}
        if(Setup){
            ClearFleet();
            QualityMesh=Mesh(NativeLOD,FTransform::Identity);
            const auto& SourceLevels=Config->GetArrayField(TEXT("levels"));
            const int LOD=Order[Index];
            auto Cutoff=[&](int Level){return SourceLevels[Level]->AsObject()->GetNumberField(TEXT("min_pixels"));};
            const double Pixels=LOD==0?1.5*Cutoff(0):.5*(Cutoff(LOD-1)+Cutoff(LOD));
            if(Pixels<=0){Finish(false);return;}
            const double NativeRadius = NativeLOD->GetBounds().SphereRadius;
            if (NativeRadius <= 0 || Radius <= 0) { Finish(false); return; }
            OneCamera((NativeRadius / Radius)*1080/(FMath::Tan(FMath::DegreesToRadians(21.0))*Pixels));
            WaitUntil=Now+.5;
            Setup=false;
            return;
        }
        if(Now<WaitUntil)return;LODOrder.Add(MakeShared<FJsonValueNumber>(NativeLevel(QualityMesh)));Screenshot(FString::Printf(TEXT("lod_roundtrip_%d"),Index));Index++;Setup=true;return;}
    if(Phase==3){TickPhysics(Now);return;}
    if(Phase==4){
        const int ExpectedRows=AutoMode?1:16;
        if(Index==ExpectedRows){
            bool Good=Results.Num()==ExpectedRows && Checks->GetBoolField(TEXT("bounds_passed"))
                && Checks->GetBoolField(TEXT("axis_passed"));
            if(!AutoMode){
                Good&=Images.Num()==12;
                for(const TCHAR* Field:{TEXT("lod_roundtrip_passed"),TEXT("pivots_passed"),TEXT("colliders_passed"),
                    TEXT("restored_passed"),TEXT("quality_passed")})Good&=Checks->GetBoolField(Field);
            }
            for(auto Value:Results){
                auto R=Value->AsObject();
                Good&=R->GetNumberField(TEXT("native_predicted_lod"))>=0 && R->GetNumberField(TEXT("native_predicted_lod"))<4 &&
                    R->GetNumberField(TEXT("frames"))>=120 && R->GetNumberField(TEXT("draws"))>0 &&
                    R->GetNumberField(TEXT("fps"))>0 && R->GetNumberField(TEXT("p95_ms"))>0;
            }
            Finish(Good);
            return;
        }
        int Counts[]={1,10,50,100};
        FString Modes[]={TEXT("base"),TEXT("lod"),TEXT("instanced"),TEXT("combined")};
        int Copies=AutoMode?AutoCopies:Counts[Index/4];
        FString Mode=AutoMode?AutoStrategy:Modes[Index%4];
        if(Setup){Arrange(Copies,Mode);WaitUntil=Now+1.5;Frames=0;Measuring=false;FrameTimes.Empty();DrawTotal=0;Setup=false;return;}
        if(!Measuring){if(Now<WaitUntil||++Frames<45)return;Measuring=true;SampleStart=Now;Previous=Now;return;}
        FrameTimes.Add((Now-Previous)*1000);Previous=Now;DrawTotal+=GNumDrawCallsRHI[0];if(Now-SampleStart<2||FrameTimes.Num()<120)return;
        TArray<TSharedPtr<FJsonValue>> Samples;
        Samples.Reserve(FrameTimes.Num());
        for(double Time:FrameTimes) Samples.Add(MakeShared<FJsonValueNumber>(Time));
        FrameTimes.Sort();
        auto Row=Obj();
        Row->SetArrayField(TEXT("frame_ms"),Samples);
        Row->SetNumberField(TEXT("copies"),Copies);
        Row->SetStringField(TEXT("mode"),Mode);
        Row->SetNumberField(TEXT("frames"),FrameTimes.Num());
        Row->SetNumberField(TEXT("fps"),FrameTimes.Num()/(Now-SampleStart));
        Row->SetNumberField(TEXT("p95_ms"),FrameTimes[FMath::CeilToInt(FrameTimes.Num()*.95)-1]);
        Row->SetNumberField(TEXT("draws"),DrawTotal/FrameTimes.Num());
        const int64 LocalBytes=MemoryUsage?MemoryUsage(*GRHIAdapterName):-1;
        Row->SetNumberField(TEXT("video_local_mib"),LocalBytes<0?-1.:LocalBytes/1048576.);Row->SetNumberField(TEXT("native_predicted_lod"),(Mode==TEXT("lod")||Mode==TEXT("combined"))?NativeLevel(Cast<UStaticMeshComponent>(Fleet[0])):0);
        Results.Add(MakeShared<FJsonValueObject>(Row));
        Save();
        if(Done)return;
        UE_LOG(LogTemp,Display,TEXT("MESHRECIPE %d %s p95 %.3f"),Copies,*Mode,Row->GetNumberField(TEXT("p95_ms")));
        if(AutoMode || Copies==1 || Copies==100){
            const FString Prefix=AutoMode?TEXT("auto_"):TEXT("");
            Screenshot(Prefix+Mode+FString::Printf(TEXT("_%d"),Copies));
        }
        Index++;
        Setup=true;
        return;
    }

}
