FROM maven:3.9.11-eclipse-temurin-21 AS build

WORKDIR /build
COPY pom.xml .
RUN mvn -B -DskipTests dependency:go-offline
COPY src ./src
RUN mvn -B -DskipTests package

# obraz jre alpine zawiera wget dla kontroli healthcheck
FROM eclipse-temurin:21-jre-alpine

WORKDIR /app
RUN adduser -D appuser
COPY --from=build /build/target/eureka-server.jar /app/eureka-server.jar
RUN chown appuser:appuser /app/eureka-server.jar
USER appuser
EXPOSE 8761
ENTRYPOINT ["java", "-jar", "/app/eureka-server.jar"]
