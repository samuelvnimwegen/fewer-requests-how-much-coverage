package generations;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.BeforeClass;
import org.testng.annotations.Test;
import java.util.HashMap;
import java.util.Map;

public class Home extends RestAssuredClient {

    @BeforeClass
    public void setupDatabase() {
        Response response = get("/createdb", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testGetHomeInfo() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        Response response = get("/", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getBody().asString(), 
            "{\"message\":\"VAmPI the Vulnerable API\",\"help\":\"VAmPI is a vulnerable on purpose API. It was created in order to evaluate the efficiency of third party tools in identifying vulnerabilities in APIs but it can also be used in learning/teaching purposes.\",\"vulnerable\":1}");
    }

    @Test
    public void testGetHomeInfoUnsupportedMediaType() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "text/plain");
        Response response = get("/", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 406);
    }

    @Test
    public void testGetHomeInfoNoAcceptHeader() {
        Response response = get("/", null, null, null);
        Assert.assertEquals(response.getStatusCode(), 406);
    }

    @Test
    public void testGetHomeInfoApplicationXML() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/xml");
        Response response = get("/", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 406);
    }

    @Test
    public void testGetHomeInfoWithInvalidHeader() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json");
        headers.put("Invalid-Header", "test");
        Response response = get("/", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getBody().asString(), 
            "{\"message\":\"VAmPI the Vulnerable API\",\"help\":\"VAmPI is a vulnerable on purpose API. It was created in order to evaluate the efficiency of third party tools in identifying vulnerabilities in APIs but it can also be used in learning/teaching purposes.\",\"vulnerable\":1}");
    }

    @Test
    public void testGetHomeInfoMalformedHeader() {
        Map<String, Object> headers = new HashMap<>();
        headers.put("Accept", "application/json; charset=UTF-8");
        Response response = get("/", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertEquals(response.getBody().asString(), 
            "{\"message\":\"VAmPI the Vulnerable API\",\"help\":\"VAmPI is a vulnerable on purpose API. It was created in order to evaluate the efficiency of third party tools in identifying vulnerabilities in APIs but it can also be used in learning/teaching purposes.\",\"vulnerable\":1}");
    }
}