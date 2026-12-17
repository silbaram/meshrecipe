#pragma once
#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "GameFramework/GameModeBase.h"
#include "Dom/JsonObject.h"
#include "MeshRecipeBenchmark.generated.h"

class UStaticMesh;
class UStaticMeshComponent;
class UPrimitiveComponent;
class UCameraComponent;
class UDirectionalLightComponent;
class UMaterialInterface;

UCLASS()
class AMeshRecipeBenchmark : public AActor {
    GENERATED_BODY()
public:
    AMeshRecipeBenchmark();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
private:
    TSharedPtr<FJsonObject> Config,Report,Checks;
    TArray<TSharedPtr<FJsonValue>> Results,Images,LODOrder;
    UPROPERTY() TArray<TObjectPtr<UStaticMesh>> Levels;
    UPROPERTY() TObjectPtr<UStaticMesh> NativeLOD;
    UPROPERTY() TObjectPtr<UCameraComponent> Camera;
    UPROPERTY() TObjectPtr<UDirectionalLightComponent> Sun;
    UPROPERTY() TObjectPtr<UStaticMeshComponent> Floor;
    UPROPERTY() TObjectPtr<UStaticMeshComponent> QualityMesh;
    UPROPERTY() TObjectPtr<UMaterialInterface> MaskMaterial;
    UPROPERTY() TArray<TObjectPtr<USceneComponent>> Fleet;
    UPROPERTY() TArray<TObjectPtr<USceneComponent>> PhysicsComponents;
    TMap<FString,USceneComponent*> Pivots;
    TMap<UPrimitiveComponent*,FString> Membership;
    TMap<UPrimitiveComponent*,FTransform> Originals;
    TArray<UPrimitiveComponent*> Shapes;
    FString Output;
    FVector Center;
    double Radius=1,Start=0,WaitUntil=0,Previous=0,SampleStart=0,DrawTotal=0;
    int Phase=0,Index=0,Stage=0,Frames=0;
    bool Setup=true,Measuring=false,Done=false;
    bool PhysicsOnly=false, AutoMode=false;
    int AutoCopies=0;
    FString AutoStrategy;
    TArray<double> FrameTimes;
    TArray<int> Perm,Signs;
    TArray<FColor> ReferenceColor,ReferenceMask,CurrentColor;
    TArray<FColor> PhysicsBackground,RestImage;
    TArray<TSharedPtr<FJsonValue>> PhysicsCaptures;
    FString PendingScreenshot;
    double CaptureDeadline=0;
    int CompletedCaptures=0, MotionPixels=0;
    int PendingView=0,PendingLOD=0;
    bool PendingQuality=false,PendingMask=false;
    void ScreenshotCaptured(int32 Width,int32 Height,const TArray<FColor>& Colors);
    void CaptureError(const FString& Message);
    bool RecordPose(const FString& Name,const TArray<FColor>& Colors);
    void TickPhysics(double Now);
    void* MemoryDll=nullptr;
    using MemoryFn=int64(*)(const TCHAR*);
    MemoryFn MemoryUsage=nullptr;
    FVector V(const TArray<TSharedPtr<FJsonValue>>& Values,bool Scale=true) const;
    FVector CV(const FVector& Value,bool Scale=true) const;
    void Studio();
    void ClearFleet();
    UStaticMeshComponent* Mesh(UStaticMesh* Asset,const FTransform& Transform,bool Track=true);
    void OneCamera(double Distance);
    void Arrange(int Copies,const FString& Mode);
    void Screenshot(const FString& Name);
    int NativeLevel(UStaticMeshComponent* Component);
    bool MakePhysics();
    void Pose(double Angle);
    FVector Expected(FVector Point,FString Group,double Angle) const;
    bool CheckPhysics(double Angle);
    void Save();
    void Finish(bool Passed);
};

UCLASS()
class AMeshRecipeGameMode : public AGameModeBase {
    GENERATED_BODY()
public:
    AMeshRecipeGameMode();
    virtual void StartPlay() override;
};
